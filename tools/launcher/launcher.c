/*
 * ceres — Windows launcher
 *
 * A silent (no console window) launcher that starts the FastAPI backend and the
 * Next.js frontend as hidden child processes, waits for the backend /health
 * endpoint, then optionally opens the browser. It lives in the notification
 * area (system tray) so the whole stack can be opened, restarted or stopped
 * from one place, and it is safe to register as a Windows start-up item.
 *
 * A third, optional child is the live-quote sidecar ceres-stream (Rust,
 * backend\native\ceres_stream): started when it is built, in a job of its own,
 * so a backend restart or reload no longer cuts every quote stream. The
 * frontend is told where it is (STREAM_API_URL, `off` when not running).
 *
 * Both children are placed in a Job Object with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
 * so closing the launcher (or killing it) always tears the servers down too —
 * no orphaned uvicorn/node processes.
 *
 * Build: see build.bat (MinGW gcc) in this directory.
 *
 * Command line flags:
 *   --no-browser        do not open the browser once the backend is healthy
 *   --no-reload         run the backend WITHOUT auto-reload (it is the default)
 *   --reload            force auto-reload even with --prod
 *   --prod              insist on `next start` (implies --no-reload); this is
 *                       already the default whenever a build exists
 *   --dev               run `next dev` (hot reload of UI edits, ~1.2 GB)
 *                       Neither given: `next start` when .next\BUILD_ID exists,
 *                       else `next dev` with a tray notice to run npm run build.
 *   --local-only        the frontend answers on this machine only (default: the
 *                       whole network can open it, e.g. a phone on the Wi-Fi)
 *   --backend-port N    backend port (default 9317)
 *   --frontend-port N   frontend port (default 9318)
 *   --stream-port N     live-quote sidecar port (default 9319)
 *   --no-stream         do not start the sidecar: live quotes come from the
 *                       backend's own routes (they do anyway when it is not built)
 *   --host NAME         host name to open (default ceres.localhost)
 *   --root PATH         repository root (only needed if the exe lives outside it)
 *   --install-startup   register in HKCU\...\Run and exit
 *   --uninstall-startup remove the HKCU\...\Run entry and exit
 *   --stop              signal a running launcher instance to quit and exit
 *   --restart           ask a running launcher to restart both servers (= tray
 *                       "Restart servers"), exit 1 when none is running
 *   --mode dev|prod     switch a running launcher's frontend to `next dev` /
 *                       `next start` on the SAME port (= tray "Switch frontend
 *                       to ..."); the backend is not touched. Waits until the
 *                       frontend answers again: exit 0, 1 = no launcher running,
 *                       2 = it did not come back within 90 s. `prod` serves the
 *                       build that exists — run `npm run build` first.
 *   --update-symbols    have the backend read the search box's symbol list again
 *                       now (= tray "Update symbol list now"; it does so weekly
 *                       by itself). Waits for the end, ~2 min: exit 0, 1 = the
 *                       backend does not answer or refused, 2 = something was
 *                       not updated (the tray balloon and /api/stock/search-listing
 *                       say what).
 */

#include <winsock2.h>   /* must precede windows.h */
#include <ws2tcpip.h>
#include <windows.h>
#include <shellapi.h>
#include <winhttp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "resource.h"

#define APP_NAME        L"ceres"
/* Until the rename to ceres (2026-12-03) this was BloombergTerminal.exe. The mutex and the window
 * class keep that name on purpose: a launcher built before the rename (an old
 * BloombergTerminal.exe a log-on task still points at) must see this one as
 * already running, and --stop / --restart / --mode must reach either. */
#define MUTEX_NAME      L"Local\\BloombergTerminalLauncher"
#define WNDCLASS_NAME   L"BloombergTerminalLauncherWnd"
#define RUNKEY_PATH     L"Software\\Microsoft\\Windows\\CurrentVersion\\Run"
#define RUNKEY_VALUE    L"ceres"
#define RUNKEY_LEGACY   L"BloombergTerminal"    /* moved to RUNKEY_VALUE on start */
/* Remembers where the repo is, so a copy of the exe parked somewhere with no
 * package.json above it (the Start-up folder, a Desktop copy) still works. */
#define ROOTKEY_PATH    L"Software\\ceres"
#define ROOTKEY_LEGACY  L"Software\\BloombergTerminal"  /* read when ROOTKEY_PATH is empty */
#define ROOTKEY_VALUE   L"Root"

/* ── configuration resolved at start-up ─────────────────────────────────── */
static wchar_t g_root[MAX_PATH];          /* repository root                 */
static wchar_t g_rootArg[MAX_PATH];       /* --root PATH, empty when unused  */
static wchar_t g_logDir[MAX_PATH];        /* <root>\logs                     */
static int     g_backendPort  = 9317;
static int     g_frontendPort = 9318;
static int     g_streamPort   = 9319;
static BOOL    g_streamWanted = TRUE;    /* --no-stream clears it */
/* The name the browser opens. `*.localhost` is mapped to the loopback address
 * by the browser itself (RFC 6761), so this needs no hosts-file entry and no
 * certificate — unlike a `.dev` name, which Chrome's preloaded HSTS list
 * forces onto HTTPS and would therefore refuse to load over plain HTTP. */
static wchar_t g_host[64]     = L"ceres.localhost";
static BOOL    g_openBrowser  = TRUE;
/* Backend auto-reload is ON by default. Without it uvicorn keeps the modules
 * it imported at start, so every Python edit is silently absent until someone
 * remembers to restart — and a missing route looks exactly like a coding bug.
 * TRUE/FALSE once parsed; -1 = not given, resolved against --prod. */
static int     g_reloadArg    = -1;
static BOOL    g_reload       = TRUE;
/* Frontend mode. `next dev` holds 1.2-1.5 GB on this app, `next start` ~110 MB
 * (measured 2026-11-26), so production is the default: a start with no flags —
 * a shortcut, a log-on entry written before the flag existed — must not cost a
 * gigabyte. --dev is for editing the UI. TRUE (--prod) / FALSE (--dev) / -1 =
 * not given; resolveMode() turns it into g_prod at every server start.
 * g_prodCli is what the command line said and never changes: it decides backend
 * reload and what the start-up entry records. g_prodArg starts equal to it and
 * is what a runtime switch (--mode / tray) changes. */
static int     g_prodCli      = -1;
static int     g_prodArg      = -1;
static BOOL    g_prod         = TRUE;
/* Production was wanted but there is no build to serve: running `next dev`. */
static BOOL    g_prodFallback = FALSE;
/* next listens on every interface, which is what lets a phone on the same
 * network open the terminal (next.config.mjs allows the LAN address for that).
 * It also means whoever can reach the port can read and write everything in
 * it - the frontend proxies to the backend from this machine, so the backend
 * sees every caller as local. --local-only binds the loopback address instead:
 * for a network that is not yours. */
static BOOL    g_localOnly    = FALSE;

/* ── runtime state ──────────────────────────────────────────────────────── */
static HANDLE  g_job          = NULL;   /* backend and everything it spawns  */
/* The frontend has a job of its own so it can be stopped alone (a mode switch)
 * with its whole tree: `next` starts start-server.js, which holds the port and
 * the memory, and that one is not killed with its parent's handle. */
static HANDLE  g_feJob        = NULL;
static HANDLE  g_backendProc  = NULL;
static HANDLE  g_frontendProc = NULL;
/* The live-quote sidecar: a job of its own, so a backend restart never takes it
 * down with it - surviving that is the whole point of running it apart. */
static HANDLE  g_stJob        = NULL;
static HANDLE  g_streamProc   = NULL;
static BOOL    g_streamExternal = FALSE;
static DWORD   g_streamDiedAt   = 0;
static int     g_streamRestarts = 0;
static BOOL    g_streamGaveUp   = FALSE;
static BOOL    g_backendExternal  = FALSE;  /* port was already being served */
static BOOL    g_frontendExternal = FALSE;
/* Self-heal: a server that dies is restarted a few times before the launcher
 * gives up and just reports it. Attempts reset once the stack is healthy again,
 * so a process that dies once a week never exhausts the budget, while one that
 * cannot start at all (bad config, missing dependency) stops thrashing. */
static DWORD   g_backendDiedAt    = 0;   /* GetTickCount when noticed, 0 = alive */
static DWORD   g_frontendDiedAt   = 0;
static int     g_backendRestarts  = 0;
static int     g_frontendRestarts = 0;
static BOOL    g_gaveUp           = FALSE;
static HWND    g_hwnd         = NULL;
static NOTIFYICONDATAW g_nid;
static BOOL    g_healthy      = FALSE;
/* GetTickCount when "Update symbol list now" was asked for, 0 = not waiting. */
static DWORD   g_symbolsSince = 0;
/* What the backend says is wrong (GET /api/health/status): the ids already
 * announced, the line for the tip and the menu, how many sync conflicts. */
static wchar_t g_statusIds[128];
static wchar_t g_statusText[256];
static int     g_statusConflicts = 0;

/* ───────────────────────────── helpers ─────────────────────────────────── */

static void notifyAs(DWORD icon, const wchar_t *title, const wchar_t *text)
{
    NOTIFYICONDATAW n = g_nid;
    n.uFlags = NIF_INFO;
    n.dwInfoFlags = icon;
    wcsncpy(n.szInfoTitle, title, ARRAYSIZE(n.szInfoTitle) - 1);
    wcsncpy(n.szInfo, text, ARRAYSIZE(n.szInfo) - 1);
    Shell_NotifyIconW(NIM_MODIFY, &n);
}

static void notify(const wchar_t *title, const wchar_t *text)
{
    notifyAs(NIIF_INFO, title, text);
}

static void setTip(const wchar_t *text)
{
    wcsncpy(g_nid.szTip, text, ARRAYSIZE(g_nid.szTip) - 1);
    g_nid.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP;
    Shell_NotifyIconW(NIM_MODIFY, &g_nid);
}

/* A directory is the repo root if it holds package.json AND backend\main.py --
 * package.json alone would happily match some unrelated Node project. */
static BOOL isRepoRoot(const wchar_t *dir)
{
    wchar_t probe[MAX_PATH];
    _snwprintf(probe, MAX_PATH, L"%s\\package.json", dir);
    if (GetFileAttributesW(probe) == INVALID_FILE_ATTRIBUTES) return FALSE;
    _snwprintf(probe, MAX_PATH, L"%s\\backend\\main.py", dir);
    return GetFileAttributesW(probe) != INVALID_FILE_ATTRIBUTES;
}

static void rememberRoot(const wchar_t *dir)
{
    HKEY k;
    if (RegCreateKeyExW(HKEY_CURRENT_USER, ROOTKEY_PATH, 0, NULL, 0,
                        KEY_WRITE, NULL, &k, NULL) != ERROR_SUCCESS) return;
    RegSetValueExW(k, ROOTKEY_VALUE, 0, REG_SZ, (const BYTE *)dir,
                   (DWORD)((wcslen(dir) + 1) * sizeof(wchar_t)));
    RegCloseKey(k);
}

static BOOL recallRoot(wchar_t *out, DWORD cch)
{
    HKEY k;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, ROOTKEY_PATH, 0, KEY_READ, &k) != ERROR_SUCCESS &&
        RegOpenKeyExW(HKEY_CURRENT_USER, ROOTKEY_LEGACY, 0, KEY_READ, &k) != ERROR_SUCCESS)
        return FALSE;
    DWORD bytes = cch * sizeof(wchar_t), type = 0;
    LONG rc = RegQueryValueExW(k, ROOTKEY_VALUE, NULL, &type, (BYTE *)out, &bytes);
    RegCloseKey(k);
    if (rc != ERROR_SUCCESS || type != REG_SZ) return FALSE;
    out[cch - 1] = 0;
    return isRepoRoot(out);
}

/* Locate the repository: --root wins, then the nearest directory at or above
 * the exe, then whatever a previous run recorded. Returns FALSE when none of
 * those is a repo, so the caller can say so instead of starting servers that
 * would only fail with a module-not-found buried in a log file. */
static BOOL resolveRoot(void)
{
    if (g_rootArg[0] && isRepoRoot(g_rootArg)) {
        wcsncpy(g_root, g_rootArg, MAX_PATH - 1);
        rememberRoot(g_root);
        return TRUE;
    }

    wchar_t exe[MAX_PATH];
    GetModuleFileNameW(NULL, exe, MAX_PATH);
    wchar_t *slash = wcsrchr(exe, L'\\');
    if (slash) *slash = 0;

    wcsncpy(g_root, exe, MAX_PATH - 1);
    for (int up = 0; up < 4; up++) {
        if (isRepoRoot(g_root)) {
            rememberRoot(g_root);
            return TRUE;
        }
        wchar_t *t = wcsrchr(g_root, L'\\');
        if (!t) break;
        *t = 0;
    }

    return recallRoot(g_root, MAX_PATH);
}

/* Resolve an executable through PATH. Returns TRUE and fills out[] on success. */
static BOOL findExe(const wchar_t *name, wchar_t *out, DWORD cch)
{
    DWORD n = SearchPathW(NULL, name, L".exe", cch, out, NULL);
    return n > 0 && n < cch;
}

/* Logs are capped (2026-12-10: backend.log and frontend.log had reached 57 MB
 * each, appended to since the first run). Past LOG_MAX_BYTES a log is copied to
 * <name>.1, replacing the previous one, and emptied in place. In place, not
 * renamed: a running server writes through an inherited append-only handle,
 * and an append-only write always lands at the current end of the file, so
 * after the truncation it carries on at the top of the same, live log. A line
 * written between the copy and the truncation is lost — a window of a few ms.
 * Checked when a log is opened and every LOG_CHECK_TICKS health ticks. */
#define LOG_MAX_BYTES   (20LL * 1024 * 1024)
#define LOG_CHECK_TICKS 600   /* health timer is 1 s → every 10 min */
static const wchar_t *const LOG_FILES[] = { L"backend.log", L"frontend.log", L"stream.log" };

static void capLog(const wchar_t *file)
{
    wchar_t path[MAX_PATH], prev[MAX_PATH];
    _snwprintf(path, MAX_PATH, L"%s\\%s", g_logDir, file);
    WIN32_FILE_ATTRIBUTE_DATA fa;
    if (!GetFileAttributesExW(path, GetFileExInfoStandard, &fa)) return;
    LONGLONG size = ((LONGLONG)fa.nFileSizeHigh << 32) | fa.nFileSizeLow;
    if (size < LOG_MAX_BYTES) return;
    _snwprintf(prev, MAX_PATH, L"%s.1", path);
    if (!CopyFileW(path, prev, FALSE)) return;   /* keep the log whole rather than lose it */
    HANDLE h = CreateFileW(path, GENERIC_WRITE,
                           FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                           NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return;
    SetFilePointer(h, 0, NULL, FILE_BEGIN);
    SetEndOfFile(h);
    CloseHandle(h);
}

static void capLogs(void)
{
    for (size_t i = 0; i < ARRAYSIZE(LOG_FILES); i++) capLog(LOG_FILES[i]);
}

static HANDLE openLog(const wchar_t *file)
{
    SECURITY_ATTRIBUTES sa = { sizeof(sa), NULL, TRUE };
    wchar_t path[MAX_PATH];
    capLog(file);
    _snwprintf(path, MAX_PATH, L"%s\\%s", g_logDir, file);
    HANDLE h = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           &sa, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    return (h == INVALID_HANDLE_VALUE) ? NULL : h;
}

/* Spawn a hidden child process inside the job object, output redirected to a
 * log file. cmdline is modified in place by CreateProcessW, so pass a buffer. */
/* A job whose processes all die when its last handle closes — so the servers
 * go down with the launcher however it ends. */
static HANDLE newKillJob(void)
{
    HANDLE job = CreateJobObjectW(NULL, NULL);
    if (job) {
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION li;
        ZeroMemory(&li, sizeof(li));
        li.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        SetInformationJobObject(job, JobObjectExtendedLimitInformation, &li, sizeof(li));
    }
    return job;
}

/* Kill everything in *job, wait until it is really empty (TerminateJobObject
 * only queues the kills, and a socket still held makes the next start think the
 * port belongs to someone else), then replace it with a fresh job. */
static void emptyJob(HANDLE *job)
{
    if (!*job) return;
    TerminateJobObject(*job, 0);
    for (int i = 0; i < 50; i++) {
        JOBOBJECT_BASIC_ACCOUNTING_INFORMATION acc;
        if (!QueryInformationJobObject(*job, JobObjectBasicAccountingInformation,
                                       &acc, sizeof(acc), NULL)
            || acc.ActiveProcesses == 0) break;
        Sleep(100);
    }
    CloseHandle(*job);
    *job = newKillJob();
}

static HANDLE spawn(wchar_t *cmdline, const wchar_t *cwd, const wchar_t *logFile, HANDLE job)
{
    SECURITY_ATTRIBUTES sa = { sizeof(sa), NULL, TRUE };
    HANDLE log = openLog(logFile);

    /* A real NUL handle, not INVALID_HANDLE_VALUE: a child that shells out
     * (joblib probing the CPU count, npm, anything using subprocess) calls
     * GetStdHandle(STD_INPUT_HANDLE) and dies on an invalid one. */
    HANDLE nul = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                             &sa, OPEN_EXISTING, 0, NULL);
    if (nul == INVALID_HANDLE_VALUE) nul = NULL;

    STARTUPINFOW si;
    ZeroMemory(&si, sizeof(si));
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    if (log) {
        si.dwFlags |= STARTF_USESTDHANDLES;
        si.hStdOutput = log;
        si.hStdError  = log;
        si.hStdInput  = nul;
    }

    PROCESS_INFORMATION pi;
    ZeroMemory(&pi, sizeof(pi));

    BOOL ok = CreateProcessW(NULL, cmdline, NULL, NULL, log ? TRUE : FALSE,
                             CREATE_NO_WINDOW | CREATE_SUSPENDED | CREATE_BREAKAWAY_FROM_JOB,
                             NULL, cwd, &si, &pi);
    if (!ok) {
        /* Some hosts forbid breakaway; retry without that flag. */
        ok = CreateProcessW(NULL, cmdline, NULL, NULL, log ? TRUE : FALSE,
                            CREATE_NO_WINDOW | CREATE_SUSPENDED,
                            NULL, cwd, &si, &pi);
    }
    if (log) CloseHandle(log);
    if (nul) CloseHandle(nul);
    if (!ok) return NULL;

    if (job) AssignProcessToJobObject(job, pi.hProcess);
    ResumeThread(pi.hThread);
    CloseHandle(pi.hThread);
    return pi.hProcess;
}

/* TRUE if something is already listening on 127.0.0.1:<port>. */
static BOOL portOpen(int port)
{
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return FALSE;

    BOOL open = FALSE;
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s != INVALID_SOCKET) {
        struct sockaddr_in a;
        ZeroMemory(&a, sizeof(a));
        a.sin_family = AF_INET;
        a.sin_port = htons((u_short)port);
        a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        DWORD tmo = 400;
        setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (const char *)&tmo, sizeof(tmo));
        open = connect(s, (struct sockaddr *)&a, sizeof(a)) == 0;
        closesocket(s);
    }
    WSACleanup();
    return open;
}

/* One request to http://127.0.0.1:<backend port><path>. TRUE on HTTP 200; the
 * first cap-1 bytes of the answer go to body (may be NULL), always terminated. */
static BOOL backendRequest(const wchar_t *method, const wchar_t *path,
                           char *body, DWORD cap, int timeoutMs)
{
    BOOL ok = FALSE;
    if (body && cap) body[0] = 0;
    HINTERNET s = WinHttpOpen(L"ceres-launcher/1.0",
                              WINHTTP_ACCESS_TYPE_NO_PROXY,
                              WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    if (!s) return FALSE;
    WinHttpSetTimeouts(s, 1000, 1000, timeoutMs, timeoutMs);

    HINTERNET c = WinHttpConnect(s, L"127.0.0.1", (INTERNET_PORT)g_backendPort, 0);
    if (c) {
        HINTERNET r = WinHttpOpenRequest(c, method, path, NULL,
                                         WINHTTP_NO_REFERER,
                                         WINHTTP_DEFAULT_ACCEPT_TYPES, 0);
        if (r) {
            if (WinHttpSendRequest(r, WINHTTP_NO_ADDITIONAL_HEADERS, 0,
                                   WINHTTP_NO_REQUEST_DATA, 0, 0, 0) &&
                WinHttpReceiveResponse(r, NULL)) {
                DWORD code = 0, len = sizeof(code);
                WinHttpQueryHeaders(r, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                                    WINHTTP_HEADER_NAME_BY_INDEX, &code, &len, WINHTTP_NO_HEADER_INDEX);
                ok = (code == 200);
                DWORD used = 0, got = 0;
                while (ok && body && used + 1 < cap &&
                       WinHttpReadData(r, body + used, cap - 1 - used, &got) && got)
                    used += got;
                if (body && cap) body[used] = 0;
            }
            WinHttpCloseHandle(r);
        }
        WinHttpCloseHandle(c);
    }
    WinHttpCloseHandle(s);
    return ok;
}

/* GET http://127.0.0.1:<port>/health — TRUE on HTTP 200. */
static BOOL checkHealth(void)
{
    return backendRequest(L"GET", L"/health", NULL, 0, 1000);
}

/* ── symbol list of the search box (backend/symbol_listing.py) ──────────── */

/* The text of "key":"…" in a flat JSON answer; FALSE when absent or null. The
 * backend keeps these values ASCII without quotes or backslashes. */
static BOOL jsonText(const char *body, const char *key, wchar_t *out, int cap)
{
    char want[48];
    snprintf(want, sizeof(want), "\"%s\":\"", key);
    const char *p = strstr(body, want);
    if (!p) return FALSE;
    int n = 0;
    for (p += strlen(want); *p && *p != '"' && n < cap - 1; p++)
        out[n++] = (wchar_t)(unsigned char)*p;
    out[n] = 0;
    return TRUE;
}

/* Ask the backend to read the list again. TRUE when a run is under way (ours or
 * one it had already started); otherwise why says what is wrong. */
static BOOL symbolsStart(wchar_t *why, int cap)
{
    char body[512];
    if (!backendRequest(L"POST", L"/api/stock/search-listing/refresh", body, sizeof(body), 5000)) {
        _snwprintf(why, cap, L"The backend does not answer.");
        why[cap - 1] = 0;
        return FALSE;
    }
    if (strstr(body, "\"started\":true") || strstr(body, "already running")) return TRUE;
    if (!jsonText(body, "why", why, cap)) _snwprintf(why, cap, L"The backend refused.");
    why[cap - 1] = 0;
    return FALSE;
}

/* -1 = still running or no answer, 0 = all updated, 2 = not all of it, 1 = the
 * run is gone (the backend restarted under it). text = the result in a line. */
static int symbolsResult(wchar_t *text, int cap)
{
    static char body[16384];
    if (!backendRequest(L"GET", L"/api/stock/search-listing", body, sizeof(body), 2000)) return -1;
    if (strstr(body, "\"running\":true")) return -1;
    if (!jsonText(body, "message", text, cap)) {
        _snwprintf(text, cap, L"Stopped: the backend restarted. Ask again.");
        text[cap - 1] = 0;
        return 1;
    }
    return strstr(body, "\"last_error\":null") ? 0 : 2;
}

/* ── quote feed + cloud sync (backend/system_status.py) ─────────────────── */

#define STATUS_TICKS 30   /* health timer is 1 s */

static void tipRunning(void)
{
    if (g_statusIds[0]) {
        wchar_t tip[ARRAYSIZE(g_nid.szTip)];
        _snwprintf(tip, ARRAYSIZE(tip), APP_NAME L" - %s", g_statusText);
        tip[ARRAYSIZE(tip) - 1] = 0;
        setTip(tip);
    } else {
        setTip(g_reload ? APP_NAME L" - running (backend auto-reload)"
                        : APP_NAME L" - running");
    }
}

/* A balloon when a problem starts, when there are more conflicts than before,
 * and when all is well again. The header of the app no longer shows any of it.
 * No answer, or a backend that has not looked twice yet (it was just
 * restarted), changes nothing: neither is news. */
static void checkStatus(void)
{
    static char body[4096];
    wchar_t ids[ARRAYSIZE(g_statusIds)], text[ARRAYSIZE(g_statusText)];
    if (!backendRequest(L"GET", L"/api/health/status", body, sizeof(body), 2000)) return;
    if (!strstr(body, "\"ready\":true")) return;
    if (!jsonText(body, "ids", ids, ARRAYSIZE(ids)) ||
        !jsonText(body, "message", text, ARRAYSIZE(text))) return;
    const char *c = strstr(body, "\"conflicts\":");
    int conflicts = c ? atoi(c + strlen("\"conflicts\":")) : 0;

    BOOL fresh = conflicts > g_statusConflicts;
    wchar_t list[ARRAYSIZE(ids)], *next = NULL;
    wcscpy(list, ids);
    for (wchar_t *id = wcstok(list, L",", &next); id; id = wcstok(NULL, L",", &next))
        if (!wcsstr(g_statusIds, id)) fresh = TRUE;   /* no id is part of another */
    BOOL over = g_statusIds[0] && !ids[0];
    BOOL changed = wcscmp(text, g_statusText) != 0;

    wcscpy(g_statusIds, ids);
    wcscpy(g_statusText, text);
    g_statusConflicts = conflicts;
    if (changed) tipRunning();
    if (fresh) {
        wchar_t msg[256];
        _snwprintf(msg, ARRAYSIZE(msg), L"%s\nDetails: type STATUS in the search box.", text);
        msg[ARRAYSIZE(msg) - 1] = 0;
        notifyAs(NIIF_WARNING, APP_NAME, msg);
    } else if (over) {
        notify(APP_NAME, L"Quote feed and cloud sync are working again.");
    }
}

static void openFrontend(void)
{
    wchar_t url[128];
    _snwprintf(url, 128, L"http://%s:%d", g_host, g_frontendPort);
    ShellExecuteW(NULL, L"open", url, NULL, NULL, SW_SHOWNORMAL);
}

/* ── start-up registration (HKCU Run) ───────────────────────────────────── */

static BOOL startupEnabled(void)
{
    HKEY k;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, RUNKEY_PATH, 0, KEY_READ, &k) != ERROR_SUCCESS)
        return FALSE;
    BOOL found = RegQueryValueExW(k, RUNKEY_VALUE, NULL, NULL, NULL, NULL) == ERROR_SUCCESS;
    RegCloseKey(k);
    return found;
}

/* The entry starts the launcher the way it is running now: written as bare
 * `--no-browser`, ticking the tray item on a `--prod` launcher silently put
 * the next log-on back on `next dev` (~1.6 GB). */
static BOOL startupInstall(void)
{
    wchar_t exe[MAX_PATH], value[MAX_PATH + 160];
    GetModuleFileNameW(NULL, exe, MAX_PATH);
    _snwprintf(value, ARRAYSIZE(value), L"\"%s\" --no-browser%s%s%s",
               exe,
               /* As asked on the command line, not as resolved or switched:
                * a dev fallback for want of a build, or a switch to dev to
                * fix a UI bug, must not pin the next log-on to dev. */
               g_prodCli == TRUE ? L" --prod" : g_prodCli == FALSE ? L" --dev" : L"",
               g_reloadArg == TRUE ? L" --reload"
                   : g_reloadArg == FALSE ? L" --no-reload" : L"",
               g_localOnly ? L" --local-only" : L"");
    value[ARRAYSIZE(value) - 1] = 0;
    if (!g_streamWanted || g_streamPort != 9319) {
        size_t n = wcslen(value);
        if (!g_streamWanted)
            _snwprintf(value + n, ARRAYSIZE(value) - n, L" --no-stream");
        else
            _snwprintf(value + n, ARRAYSIZE(value) - n, L" --stream-port %d", g_streamPort);
        value[ARRAYSIZE(value) - 1] = 0;
    }
    if (g_backendPort != 9317 || g_frontendPort != 9318) {
        size_t n = wcslen(value);
        _snwprintf(value + n, ARRAYSIZE(value) - n,
                   L" --backend-port %d --frontend-port %d",
                   g_backendPort, g_frontendPort);
        value[ARRAYSIZE(value) - 1] = 0;
    }

    HKEY k;
    if (RegCreateKeyExW(HKEY_CURRENT_USER, RUNKEY_PATH, 0, NULL, 0,
                        KEY_WRITE, NULL, &k, NULL) != ERROR_SUCCESS) return FALSE;
    LONG rc = RegSetValueExW(k, RUNKEY_VALUE, 0, REG_SZ,
                             (const BYTE *)value,
                             (DWORD)((wcslen(value) + 1) * sizeof(wchar_t)));
    RegCloseKey(k);
    return rc == ERROR_SUCCESS;
}

static void startupUninstall(void)
{
    HKEY k;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, RUNKEY_PATH, 0, KEY_WRITE, &k) == ERROR_SUCCESS) {
        RegDeleteValueW(k, RUNKEY_VALUE);
        RegDeleteValueW(k, RUNKEY_LEGACY);
        RegCloseKey(k);
    }
}

/* A start-up entry written before the rename is named RUNKEY_LEGACY and starts
 * BloombergTerminal.exe. Move it to RUNKEY_VALUE pointing at this exe, keeping
 * the flags it was written with (--prod, ports ...). Only the quoted exe path
 * at the front is replaced. Nothing is written when there is no old entry. */
static void startupMigrateLegacy(void)
{
    HKEY k;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, RUNKEY_PATH, 0, KEY_READ | KEY_WRITE, &k) != ERROR_SUCCESS)
        return;
    wchar_t old[MAX_PATH + 400];
    DWORD bytes = sizeof(old) - sizeof(wchar_t), type = 0;
    if (RegQueryValueExW(k, RUNKEY_LEGACY, NULL, &type, (BYTE *)old, &bytes) == ERROR_SUCCESS &&
        type == REG_SZ) {
        old[bytes / sizeof(wchar_t)] = 0;
        const wchar_t *flags = L"";
        if (old[0] == L'"') {
            const wchar_t *close = wcschr(old + 1, L'"');
            if (close) flags = close + 1;
        }
        wchar_t exe[MAX_PATH], value[MAX_PATH + 420];
        GetModuleFileNameW(NULL, exe, MAX_PATH);
        _snwprintf(value, ARRAYSIZE(value), L"\"%s\"%s", exe, flags);
        value[ARRAYSIZE(value) - 1] = 0;
        if (RegSetValueExW(k, RUNKEY_VALUE, 0, REG_SZ, (const BYTE *)value,
                           (DWORD)((wcslen(value) + 1) * sizeof(wchar_t))) == ERROR_SUCCESS)
            RegDeleteValueW(k, RUNKEY_LEGACY);
    }
    RegCloseKey(k);
}

/* ── process management ─────────────────────────────────────────────────── */

#define MAX_RESTARTS     3
#define RESTART_DELAY_MS 5000

/* Backend: python dev_server.py --port N   (auto-reload)
 *          python -m uvicorn main:app --port N   (--no-reload) */
static void startBackend(void)
{
    wchar_t python[MAX_PATH], cmd[2048], cwd[MAX_PATH];
    if (g_backendExternal) return;
    if (!findExe(L"python.exe", python, MAX_PATH) && !findExe(L"py.exe", python, MAX_PATH)) {
        notify(APP_NAME, L"python was not found on PATH.");
        return;
    }
    _snwprintf(cwd, MAX_PATH, L"%s\\backend", g_root);
    /* Auto-reload goes through backend\dev_server.py, not `uvicorn --reload`:
     * uvicorn swaps its worker on Windows by sending it CTRL_C_EVENT, and a
     * process started the way we start it (no console window, output to a log)
     * gets that event 10-20 s late - the old code kept answering all that time.
     * dev_server.py is the same reloader with the worker terminated instead;
     * it also leaves tests\ and scripts\ out, as dev_status.py does.
     * --timeout-graceful-shutdown (no reload): a server told to stop must not
     * wait for the quote stream to end by itself, which it never does. */
    if (g_reload)
        _snwprintf(cmd, ARRAYSIZE(cmd), L"\"%s\" dev_server.py --port %d",
                   python, g_backendPort);
    else
        _snwprintf(cmd, ARRAYSIZE(cmd),
                   L"\"%s\" -m uvicorn main:app --port %d --timeout-graceful-shutdown 3",
                   python, g_backendPort);
    /* Tell the backend how it is run: /api/dev/status reports "stale" only
     * when it can be, and /api/dev/restart knows whether to touch a file
     * (reload) or simply exit and let our watchdog start it again. */
    SetEnvironmentVariableW(L"BT_SUPERVISOR", L"launcher");
    SetEnvironmentVariableW(L"BT_BACKEND_RELOAD", g_reload ? L"1" : L"0");
    g_backendProc = spawn(cmd, cwd, L"backend.log", g_job);
    g_backendDiedAt = 0;
}

/* Live-quote sidecar: backend\native\ceres_stream\target\release\ceres-stream.exe
 * --port N. Optional: not built (cargo build --release there, or setup.sh) or
 * --no-stream, and nothing starts - the frontend's /api/stream proxies then
 * use the backend's own routes, which serve the same quotes. */
static BOOL streamExe(wchar_t *out)
{
    _snwprintf(out, MAX_PATH,
               L"%s\\backend\\native\\ceres_stream\\target\\release\\ceres-stream.exe", g_root);
    return GetFileAttributesW(out) != INVALID_FILE_ATTRIBUTES;
}

static void startStream(void)
{
    wchar_t exe[MAX_PATH], cmd[MAX_PATH + 64];
    if (g_streamExternal || !g_streamWanted || !streamExe(exe)) return;
    _snwprintf(cmd, ARRAYSIZE(cmd), L"\"%s\" --port %d", exe, g_streamPort);
    g_streamProc = spawn(cmd, g_root, L"stream.log", g_stJob);
    g_streamDiedAt = 0;
}

/* Tell the frontend (inherited by every start of it) where live quotes come
 * from. A process variable beats .env.local in next, so this is authoritative:
 * `off` sends the stream proxies straight to the backend instead of trying a
 * port nobody listens on first. */
static void setStreamEnv(void)
{
    wchar_t url[64];
    if (g_streamProc || g_streamExternal)
        _snwprintf(url, ARRAYSIZE(url), L"http://127.0.0.1:%d", g_streamPort);
    else
        wcscpy(url, L"off");
    SetEnvironmentVariableW(L"STREAM_API_URL", url);
}

/* Frontend: node node_modules/next/dist/bin/next dev|start --port N */
static void startFrontend(void)
{
    wchar_t node[MAX_PATH], cmd[2048], nextBin[MAX_PATH];
    if (g_frontendExternal) return;
    if (!findExe(L"node.exe", node, MAX_PATH)) {
        notify(APP_NAME, L"node was not found on PATH.");
        return;
    }
    _snwprintf(nextBin, MAX_PATH, L"%s\\node_modules\\next\\dist\\bin\\next", g_root);

    /* Without this check node reports MODULE_NOT_FOUND into frontend.log and
     * the tray just sits there saying "starting". Say it out loud. */
    if (GetFileAttributesW(nextBin) == INVALID_FILE_ATTRIBUTES) {
        notify(APP_NAME, L"next is not installed in this project. "
                         L"Run npm install in the repository first.");
        setTip(APP_NAME L" - dependencies missing");
        return;
    }
    _snwprintf(cmd, ARRAYSIZE(cmd), L"\"%s\" \"%s\" %s --port %d%s",
               node, nextBin, g_prod ? L"start" : L"dev", g_frontendPort,
               g_localOnly ? L" -H 127.0.0.1" : L"");
    g_frontendProc = spawn(cmd, g_root, L"frontend.log", g_feJob);
    g_frontendDiedAt = 0;
}

/* Wait until nothing answers on <port>, up to timeoutMs. TRUE once it is free. */
static BOOL waitPortFree(int port, DWORD timeoutMs)
{
    DWORD start = GetTickCount();
    while (portOpen(port)) {
        if (GetTickCount() - start >= timeoutMs) return FALSE;
        Sleep(200);
    }
    return TRUE;
}

/* `npm run build` leaves .next\BUILD_ID; `next dev` writes under .next\dev and
 * never creates it, and a failed build removes it. */
static BOOL hasBuild(void)
{
    wchar_t probe[MAX_PATH];
    _snwprintf(probe, MAX_PATH, L"%s\\.next\\BUILD_ID", g_root);
    return GetFileAttributesW(probe) != INVALID_FILE_ATTRIBUTES;
}

/* Decide dev/prod and backend reload. Runs at every start (tray "Restart
 * servers" included), so running npm run build and restarting is enough to
 * leave the fallback — no relaunch of the launcher. */
static void resolveFrontendMode(void)
{
    g_prod = (g_prodArg == -1) ? TRUE : g_prodArg;
    /* `next start` without a build exits at once ("Could not find a production
     * build") and the watchdog would restart it into the same wall three
     * times. Serving dev is slow on memory, not broken — and it says why. */
    g_prodFallback = g_prod && !hasBuild();
    if (g_prodFallback) g_prod = FALSE;
}

static void resolveMode(void)
{
    resolveFrontendMode();
    /* Backend reload: an explicit --prod keeps its old meaning (nothing is
     * being edited, so no reload). Production by default does not — Python
     * edits are still picked up unless --no-reload says otherwise. Read from
     * the command line, so switching the frontend never changes it. */
    g_reload = (g_reloadArg != -1) ? g_reloadArg : (g_prodCli != TRUE);
}

static void startServers(void)
{
    resolveMode();
    if (g_prodFallback)
        notify(APP_NAME, L"No production build (.next\\BUILD_ID) - running next dev "
                         L"(~1.2 GB). Run npm run build, then Restart servers.");
    g_backendRestarts = g_frontendRestarts = 0;
    g_backendDiedAt = g_frontendDiedAt = 0;
    g_gaveUp = FALSE;

    /* A port that already answers belongs to a server someone else started -
     * a manual `npm run dev`, or a previous launcher. Attach to it instead of
     * spawning a child that would only die with EADDRINUSE. */
    g_backendExternal  = portOpen(g_backendPort);
    g_frontendExternal = portOpen(g_frontendPort);
    g_streamExternal   = g_streamWanted && portOpen(g_streamPort);
    g_streamRestarts = 0;
    g_streamDiedAt   = 0;
    g_streamGaveUp   = FALSE;

    /* The sidecar first, so the frontend is told it runs before it starts. */
    startStream();
    setStreamEnv();
    startBackend();
    startFrontend();
}

static void stopServers(void)
{
    /* Deliberate: clear the death marks first so the timer does not read the
     * kill below as a crash and helpfully restart what we just stopped. */
    g_backendDiedAt = g_frontendDiedAt = g_streamDiedAt = 0;

    /* TerminateProcess only queues the kill. Wait for each process to be gone,
     * or Restart's portOpen() below still finds the old server listening, takes
     * it for an external one and starts nothing - the backend then stays down. */
    if (g_backendProc) {
        TerminateProcess(g_backendProc, 0);
        WaitForSingleObject(g_backendProc, 5000);
        CloseHandle(g_backendProc);
        g_backendProc = NULL;
    }
    if (g_frontendProc) {
        TerminateProcess(g_frontendProc, 0);
        WaitForSingleObject(g_frontendProc, 5000);
        CloseHandle(g_frontendProc);
        g_frontendProc = NULL;
    }
    /* Closing the job kills anything the children spawned (uvicorn reloader's
     * worker - the process that actually holds the port - and next's workers).
     * Kill them explicitly and wait until the job is empty, for the same reason.
     * Recreate it for a later restart. */
    if (g_streamProc) {
        TerminateProcess(g_streamProc, 0);
        WaitForSingleObject(g_streamProc, 5000);
        CloseHandle(g_streamProc);
        g_streamProc = NULL;
    }
    emptyJob(&g_job);
    emptyJob(&g_feJob);
    emptyJob(&g_stJob);
}

/* Stop the frontend alone, whole tree, and wait for its port. */
static void stopFrontend(void)
{
    g_frontendDiedAt = 0;   /* not a crash: the timer must not restart it */
    if (g_frontendProc) {
        TerminateProcess(g_frontendProc, 0);
        WaitForSingleObject(g_frontendProc, 5000);
        CloseHandle(g_frontendProc);
        g_frontendProc = NULL;
    }
    emptyJob(&g_feJob);
    waitPortFree(g_frontendPort, 8000);
}

/* One frontend, on one port, in whichever mode is asked — so the user and an
 * agent debugging a UI bug look at the same server. dev = hot reload, ~1.2 GB;
 * prod = the existing build, ~110 MB. The backend keeps running. */
static void switchFrontend(BOOL prod)
{
    if (g_frontendExternal) {
        notify(APP_NAME, L"The frontend on this port was not started by the launcher "
                         L"- stop it first, then switch.");
        return;
    }
    g_prodArg = prod;
    setTip(prod ? APP_NAME L" - switching frontend to production..."
                : APP_NAME L" - switching frontend to dev...");
    stopFrontend();
    resolveFrontendMode();
    g_frontendRestarts = 0;
    g_gaveUp = FALSE;
    startFrontend();
    if (g_prodFallback)
        notify(APP_NAME, L"No production build (.next\\BUILD_ID) - still next dev. "
                         L"Run npm run build, then switch again.");
    else
        notify(APP_NAME, g_prod ? L"Frontend: next start (production build)."
                                : L"Frontend: next dev (hot reload, ~1.2 GB).");
    setTip(g_prod ? APP_NAME L" - running (frontend production)"
                  : APP_NAME L" - running (frontend dev)");
}

/* ── tray menu ──────────────────────────────────────────────────────────── */

static void showMenu(void)
{
    HMENU m = CreatePopupMenu();
    wchar_t open[128], api[64];
    _snwprintf(open, 128, L"Open Terminal  (%s:%d)", g_host, g_frontendPort);
    _snwprintf(api,  64, L"Backend API docs  (:%d)", g_backendPort);

    AppendMenuW(m, MF_STRING | (g_healthy ? 0 : MF_GRAYED), IDM_OPEN, open);
    AppendMenuW(m, MF_STRING, IDM_APIDOCS, api);
    /* Which frontend is running is a memory question (~110 MB vs ~1.2 GB):
     * shown, not clickable. */
    AppendMenuW(m, MF_STRING | MF_GRAYED, 0,
                g_prod ? L"Frontend: next start (production)"
                : g_prodFallback ? L"Frontend: next dev - no build, run npm run build"
                : L"Frontend: next dev (hot reload)");
    AppendMenuW(m, MF_STRING | (g_frontendExternal ? MF_GRAYED : 0),
                g_prod ? IDM_MODE_DEV : IDM_MODE_PROD,
                g_prod ? L"Switch frontend to dev (to fix UI, ~1.2 GB)"
                       : L"Switch frontend to production (build it first)");
    /* Where live quotes come from - shown, not clickable. */
    wchar_t quotes[96], exe[MAX_PATH];
    if (!g_streamWanted)
        wcscpy(quotes, L"Quotes: backend (--no-stream)");
    else if (g_streamProc || g_streamExternal)
        _snwprintf(quotes, ARRAYSIZE(quotes), L"Quotes: ceres-stream (:%d)", g_streamPort);
    else if (!streamExe(exe))
        wcscpy(quotes, L"Quotes: backend (ceres-stream not built)");
    else
        wcscpy(quotes, L"Quotes: backend (ceres-stream down, see logs\\stream.log)");
    AppendMenuW(m, MF_STRING | MF_GRAYED, 0, quotes);
    AppendMenuW(m, MF_STRING | MF_GRAYED, 0,
                g_statusIds[0] ? g_statusText : L"Feed and sync: no problem reported");
    AppendMenuW(m, MF_SEPARATOR, 0, NULL);
    AppendMenuW(m, MF_STRING | (g_healthy && !g_symbolsSince ? 0 : MF_GRAYED), IDM_SYMBOLS,
                g_symbolsSince ? L"Updating symbol list..." : L"Update symbol list now (~2 min)");
    AppendMenuW(m, MF_STRING, IDM_RESTART, L"Restart servers");
    AppendMenuW(m, MF_STRING, IDM_LOGS,    L"Open logs folder");
    AppendMenuW(m, MF_SEPARATOR, 0, NULL);
    AppendMenuW(m, MF_STRING | (startupEnabled() ? MF_CHECKED : 0), IDM_STARTUP,
                L"Run at Windows start-up");
    AppendMenuW(m, MF_SEPARATOR, 0, NULL);
    AppendMenuW(m, MF_STRING, IDM_QUIT, L"Quit (stops servers)");

    POINT p;
    GetCursorPos(&p);
    SetForegroundWindow(g_hwnd);
    TrackPopupMenu(m, TPM_RIGHTBUTTON, p.x, p.y, 0, g_hwnd, NULL);
    PostMessageW(g_hwnd, WM_NULL, 0, 0);
    DestroyMenu(m);
}

/* ── window proc ────────────────────────────────────────────────────────── */

#define TIMER_HEALTH 1
static int g_healthTicks = 0;

static LRESULT CALLBACK WndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp)
{
    switch (msg) {
    case WM_TRAYICON:
        if (LOWORD(lp) == WM_RBUTTONUP || LOWORD(lp) == WM_CONTEXTMENU) showMenu();
        else if (LOWORD(lp) == WM_LBUTTONDBLCLK) openFrontend();
        return 0;

    case WM_TIMER:
        if (wp == TIMER_HEALTH) {
            DWORD now = GetTickCount();
            static int logTicks = 0;
            if (++logTicks >= LOG_CHECK_TICKS) { logTicks = 0; capLogs(); }

            /* Notice a child that exited on its own. The servers run hidden, so
             * the tray is the only place this could ever be reported. */
            if (g_backendProc && WaitForSingleObject(g_backendProc, 0) == WAIT_OBJECT_0) {
                CloseHandle(g_backendProc);
                g_backendProc = NULL;
                g_backendDiedAt = now;
                g_healthy = FALSE;
                setTip(APP_NAME L" - backend stopped");
            }
            if (g_frontendProc && WaitForSingleObject(g_frontendProc, 0) == WAIT_OBJECT_0) {
                CloseHandle(g_frontendProc);
                g_frontendProc = NULL;
                g_frontendDiedAt = now;
                setTip(APP_NAME L" - frontend stopped");
            }
            /* The sidecar going down is not an outage (the proxies fall back to
             * the backend), so it does not touch the tip or g_healthy. */
            if (g_streamProc && WaitForSingleObject(g_streamProc, 0) == WAIT_OBJECT_0) {
                CloseHandle(g_streamProc);
                g_streamProc = NULL;
                g_streamDiedAt = now;
            }

            /* A server we attached to (not ours) that has gone away: from now on
             * it is ours to run. Without this an attach that raced a dying
             * server left the stack down with nothing watching it. */
            if ((now / 1000) % 5 == 0) {
                if (g_backendExternal && !portOpen(g_backendPort)) {
                    g_backendExternal = FALSE;
                    g_backendDiedAt = now;
                    g_healthy = FALSE;
                    setTip(APP_NAME L" - backend stopped");
                }
                if (g_frontendExternal && !portOpen(g_frontendPort)) {
                    g_frontendExternal = FALSE;
                    g_frontendDiedAt = now;
                    setTip(APP_NAME L" - frontend stopped");
                }
                if (g_streamExternal && !portOpen(g_streamPort)) {
                    g_streamExternal = FALSE;
                    g_streamDiedAt = now;
                }
            }

            /* Bring it back. The delay keeps a crash-on-start from spinning.
             * Empty the job first: the process we watch is only the top of the
             * tree. When it dies, what it started (the uvicorn worker, its pool
             * workers, next's start-server.js) keeps running - holding memory,
             * and sometimes the port, so the new server would just fail to bind
             * while the old one went on answering /health. */
            if (g_backendDiedAt && now - g_backendDiedAt >= RESTART_DELAY_MS) {
                if (g_backendRestarts < MAX_RESTARTS) {
                    g_backendRestarts++;
                    notify(APP_NAME, L"Backend stopped - restarting it.");
                    g_healthTicks = 0;
                    emptyJob(&g_job);
                    waitPortFree(g_backendPort, 3000);
                    startBackend();
                } else if (!g_gaveUp) {
                    g_gaveUp = TRUE;
                    g_backendDiedAt = 0;
                    setTip(APP_NAME L" - backend keeps failing");
                    notify(APP_NAME, L"Backend failed to stay up after 3 restarts. "
                                     L"See logs\\backend.log.");
                }
            }
            if (g_frontendDiedAt && now - g_frontendDiedAt >= RESTART_DELAY_MS) {
                if (g_frontendRestarts < MAX_RESTARTS) {
                    g_frontendRestarts++;
                    notify(APP_NAME, L"Frontend stopped - restarting it.");
                    emptyJob(&g_feJob);
                    waitPortFree(g_frontendPort, 3000);
                    startFrontend();
                } else if (!g_gaveUp) {
                    g_gaveUp = TRUE;
                    g_frontendDiedAt = 0;
                    setTip(APP_NAME L" - frontend keeps failing");
                    notify(APP_NAME, L"Frontend failed to stay up after 3 restarts. "
                                     L"See logs\\frontend.log.");
                }
            }

            if (g_streamDiedAt && now - g_streamDiedAt >= RESTART_DELAY_MS) {
                if (g_streamRestarts < MAX_RESTARTS) {
                    g_streamRestarts++;
                    emptyJob(&g_stJob);
                    waitPortFree(g_streamPort, 3000);
                    startStream();
                } else if (!g_streamGaveUp) {
                    g_streamGaveUp = TRUE;
                    g_streamDiedAt = 0;
                    notify(APP_NAME, L"Quote stream sidecar keeps failing - live quotes come "
                                     L"from the backend. See logs\\stream.log.");
                }
            }

            /* Every 3 s, and not in the first 3: the answer to what the tray asked. */
            if (g_symbolsSince && g_healthy && (now - g_symbolsSince) / 1000 % 3 == 2) {
                wchar_t text[256];
                int res = symbolsResult(text, ARRAYSIZE(text));
                if (res >= 0) {
                    g_symbolsSince = 0;
                    notify(res == 0 ? L"Symbol list updated" : L"Symbol list", text);
                }
            }

            static int statusTicks = 0;
            if (g_healthy && ++statusTicks >= STATUS_TICKS) { statusTicks = 0; checkStatus(); }

            if (!g_healthy && !g_gaveUp) {
                g_healthTicks++;
                if (checkHealth()) {
                    g_healthy = TRUE;
                    /* A stack that came back up earns its restart budget back. */
                    g_backendRestarts = g_frontendRestarts = g_streamRestarts = 0;
                    tipRunning();
                    notify(APP_NAME,
                           (g_backendExternal || g_frontendExternal)
                           ? L"Running. Attached to a server that was already up."
                           : L"Backend and frontend are up.");
                    if (g_openBrowser) openFrontend();
                } else if (g_healthTicks == 60) {
                    setTip(APP_NAME L" - backend not responding");
                    notify(APP_NAME, L"Backend did not answer /health after 60s. "
                                     L"Check logs\\backend.log.");
                }
            }
        }
        return 0;

    case WM_COMMAND:
        switch (LOWORD(wp)) {
        case IDM_OPEN:    openFrontend(); break;
        case IDM_APIDOCS: {
            wchar_t url[128];
            _snwprintf(url, 128, L"http://localhost:%d/docs", g_backendPort);
            ShellExecuteW(NULL, L"open", url, NULL, NULL, SW_SHOWNORMAL);
            break;
        }
        case IDM_RESTART:
            stopServers();
            g_healthy = FALSE;
            g_healthTicks = 0;
            setTip(APP_NAME L" — restarting...");
            /* The servers we just stopped may hold their sockets a moment longer.
             * Only one still answering after this is someone else's. */
            if (!g_backendExternal)  waitPortFree(g_backendPort, 8000);
            if (!g_frontendExternal) waitPortFree(g_frontendPort, 8000);
            if (!g_streamExternal)   waitPortFree(g_streamPort, 8000);
            startServers();
            break;
        case IDM_SYMBOLS: {
            wchar_t why[160];
            if (g_symbolsSince) break;
            if (symbolsStart(why, ARRAYSIZE(why))) {
                g_symbolsSince = GetTickCount() | 1;   /* never the 0 that means "not waiting" */
                notify(APP_NAME, L"Updating the symbol list, about 2 minutes. Search keeps working.");
            } else {
                notify(L"Symbol list not updated", why);
            }
            break;
        }
        case IDM_MODE_DEV:  switchFrontend(FALSE); break;
        case IDM_MODE_PROD: switchFrontend(TRUE);  break;
        case IDM_LOGS:
            ShellExecuteW(NULL, L"open", g_logDir, NULL, NULL, SW_SHOWNORMAL);
            break;
        case IDM_STARTUP:
            if (startupEnabled()) {
                startupUninstall();
                notify(APP_NAME, L"Removed from Windows start-up.");
            } else if (startupInstall()) {
                notify(APP_NAME, L"Will now start with Windows.");
            }
            break;
        case IDM_QUIT:
            DestroyWindow(hwnd);
            break;
        }
        return 0;

    case WM_CLOSE:
        DestroyWindow(hwnd);
        return 0;

    case WM_DESTROY:
        KillTimer(hwnd, TIMER_HEALTH);
        Shell_NotifyIconW(NIM_DELETE, &g_nid);
        stopServers();
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

/* ── entry point ────────────────────────────────────────────────────────── */

/* --mode dev|prod: TRUE = prod, FALSE = dev, -1 = not asked. */
static int g_modeCmd = -1;
static BOOL g_symbolsCmd = FALSE;        /* --update-symbols */

static void parseArgs(BOOL *installStartup, BOOL *uninstallStartup, BOOL *stop, BOOL *restart)
{
    int argc = 0;
    LPWSTR *argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv) return;
    for (int i = 1; i < argc; i++) {
        if      (!wcscmp(argv[i], L"--no-browser"))        g_openBrowser = FALSE;
        else if (!wcscmp(argv[i], L"--reload"))            g_reloadArg = TRUE;
        else if (!wcscmp(argv[i], L"--no-reload"))         g_reloadArg = FALSE;
        else if (!wcscmp(argv[i], L"--prod"))              g_prodCli = g_prodArg = TRUE;
        else if (!wcscmp(argv[i], L"--dev"))               g_prodCli = g_prodArg = FALSE;
        else if (!wcscmp(argv[i], L"--mode") && i + 1 < argc) {
            ++i;
            if      (!wcscmp(argv[i], L"prod")) g_modeCmd = TRUE;
            else if (!wcscmp(argv[i], L"dev"))  g_modeCmd = FALSE;
        }
        else if (!wcscmp(argv[i], L"--update-symbols"))    g_symbolsCmd = TRUE;
        else if (!wcscmp(argv[i], L"--local-only"))        g_localOnly = TRUE;
        else if (!wcscmp(argv[i], L"--install-startup"))   *installStartup = TRUE;
        else if (!wcscmp(argv[i], L"--uninstall-startup")) *uninstallStartup = TRUE;
        else if (!wcscmp(argv[i], L"--stop"))              *stop = TRUE;
        else if (!wcscmp(argv[i], L"--restart"))           *restart = TRUE;
        else if (!wcscmp(argv[i], L"--backend-port")  && i + 1 < argc) g_backendPort  = _wtoi(argv[++i]);
        else if (!wcscmp(argv[i], L"--frontend-port") && i + 1 < argc) g_frontendPort = _wtoi(argv[++i]);
        else if (!wcscmp(argv[i], L"--stream-port")   && i + 1 < argc) g_streamPort   = _wtoi(argv[++i]);
        else if (!wcscmp(argv[i], L"--no-stream"))         g_streamWanted = FALSE;
        else if (!wcscmp(argv[i], L"--root") && i + 1 < argc) {
            wcsncpy(g_rootArg, argv[++i], ARRAYSIZE(g_rootArg) - 1);
            g_rootArg[ARRAYSIZE(g_rootArg) - 1] = 0;
            /* A trailing separator would double up in every path we build. */
            size_t n = wcslen(g_rootArg);
            if (n > 0 && g_rootArg[n - 1] == L'\\') g_rootArg[n - 1] = 0;
        }
        else if (!wcscmp(argv[i], L"--host") && i + 1 < argc) {
            wcsncpy(g_host, argv[++i], ARRAYSIZE(g_host) - 1);
            g_host[ARRAYSIZE(g_host) - 1] = 0;
        }
    }
    LocalFree(argv);
    /* g_prod / g_reload are settled by resolveMode() once the root is known. */
}

int WINAPI wWinMain(HINSTANCE hInst, HINSTANCE prev, LPWSTR cmdLine, int show)
{
    (void)prev; (void)cmdLine; (void)show;

    BOOL doInstall = FALSE, doUninstall = FALSE, doStop = FALSE, doRestart = FALSE;
    parseArgs(&doInstall, &doUninstall, &doStop, &doRestart);

    if (doInstall) {
        MessageBoxW(NULL, startupInstall()
                    ? L"ceres will now start with Windows."
                    : L"Could not write the start-up registry entry.",
                    APP_NAME, MB_OK | MB_ICONINFORMATION);
        return 0;
    }
    if (doUninstall) {
        startupUninstall();
        MessageBoxW(NULL, L"Removed from Windows start-up.", APP_NAME,
                    MB_OK | MB_ICONINFORMATION);
        return 0;
    }
    if (doStop || doRestart) {
        /* The launcher's window is message-only: FindWindowEx(HWND_MESSAGE)
         * is what finds it; FindWindow is kept as the fallback it always was. */
        HWND other = FindWindowExW(HWND_MESSAGE, NULL, WNDCLASS_NAME, NULL);
        if (!other) other = FindWindowW(WNDCLASS_NAME, NULL);
        if (other) PostMessageW(other, WM_COMMAND, doStop ? IDM_QUIT : IDM_RESTART, 0);
        return other ? 0 : 1;
    }
    if (g_symbolsCmd) {
        /* Straight to the backend: it needs no running launcher, only the server. */
        wchar_t text[256];
        if (!symbolsStart(text, ARRAYSIZE(text))) return 1;
        for (int i = 0; i < 600; i++) {          /* 20 min: a Yahoo cooldown is waited out */
            Sleep(2000);
            int res = symbolsResult(text, ARRAYSIZE(text));
            if (res >= 0) return res;
        }
        return 2;
    }
    if (g_modeCmd != -1) {
        HWND other = FindWindowExW(HWND_MESSAGE, NULL, WNDCLASS_NAME, NULL);
        if (!other) other = FindWindowW(WNDCLASS_NAME, NULL);
        if (!other) return 1;
        /* Sent, not posted: it returns once the old frontend is gone and the
         * new one spawned, so the port check below cannot see the old one. */
        DWORD_PTR res;
        SendMessageTimeoutW(other, WM_COMMAND, g_modeCmd ? IDM_MODE_PROD : IDM_MODE_DEV, 0,
                            SMTO_NORMAL, 30000, &res);
        for (int i = 0; i < 180; i++) {          /* 90 s */
            if (portOpen(g_frontendPort)) return 0;
            Sleep(500);
        }
        return 2;
    }

    /* Single instance: a second launch just opens the browser. */
    HANDLE mutex = CreateMutexW(NULL, TRUE, MUTEX_NAME);
    if (mutex && GetLastError() == ERROR_ALREADY_EXISTS) {
        /* Launching it again is how you ask for the window. Except with
         * --no-browser, which is what the log-on task passes: two start-up
         * mechanisms both enabled would otherwise pop a browser at every
         * log-on for no reason. */
        if (g_openBrowser) openFrontend();
        return 0;
    }

    if (!resolveRoot()) {
        MessageBoxW(NULL,
            L"Could not find the ceres repository.\n\n"
            L"This copy of the launcher is not inside the project folder, and no "
            L"previous run recorded where the project is.\n\n"
            L"Start it once from the repository itself, or pass the path:\n\n"
            L"    ceres.exe --root \"D:\\path\\to\\repo\"\n\n"
            L"To launch at log-on, use the tray menu's \"Run at Windows start-up\" "
            L"rather than copying the exe into the Start-up folder.",
            APP_NAME, MB_OK | MB_ICONERROR);
        return 1;
    }
    _snwprintf(g_logDir, MAX_PATH, L"%s\\logs", g_root);
    CreateDirectoryW(g_logDir, NULL);
    startupMigrateLegacy();

    /* Job object — children die with us, no orphaned servers. */
    g_job   = newKillJob();
    g_feJob = newKillJob();
    g_stJob = newKillJob();

    WNDCLASSEXW wc;
    ZeroMemory(&wc, sizeof(wc));
    wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = WndProc;
    wc.hInstance = hInst;
    wc.lpszClassName = WNDCLASS_NAME;
    RegisterClassExW(&wc);

    /* Message-only window: never visible, never in the taskbar. */
    g_hwnd = CreateWindowExW(0, WNDCLASS_NAME, APP_NAME, 0, 0, 0, 0, 0,
                             HWND_MESSAGE, NULL, hInst, NULL);
    if (!g_hwnd) return 1;

    HICON icon = LoadIconW(hInst, MAKEINTRESOURCEW(IDI_APPICON));
    if (!icon) icon = LoadIconW(NULL, IDI_APPLICATION);

    ZeroMemory(&g_nid, sizeof(g_nid));
    g_nid.cbSize = sizeof(g_nid);
    g_nid.hWnd = g_hwnd;
    g_nid.uID = 1;
    g_nid.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP;
    g_nid.uCallbackMessage = WM_TRAYICON;
    g_nid.hIcon = icon;
    wcsncpy(g_nid.szTip, APP_NAME L" — starting...", ARRAYSIZE(g_nid.szTip) - 1);
    Shell_NotifyIconW(NIM_ADD, &g_nid);

    startServers();
    SetTimer(g_hwnd, TIMER_HEALTH, 1000, NULL);

    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }

    if (g_job) CloseHandle(g_job);
    if (g_feJob) CloseHandle(g_feJob);
    if (g_stJob) CloseHandle(g_stJob);
    if (mutex) CloseHandle(mutex);
    return 0;
}
