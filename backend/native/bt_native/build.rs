//! Stamps the build with hashes of its sources so Python can tell a build made
//! from older source than the checkout. FNV-1a 64 over
//! `<file name> 0x00 <bytes, CR dropped> 0x00` per .rs file, files sorted by
//! name, so a CRLF and an LF checkout agree; backend/native_ext.py computes the
//! same.
//!
//!   BT_NATIVE_SOURCE_HASH   every file in src/, then bt_core's sources as
//!                           "bt_core/<name>" — the whole build (SOURCE_HASH).
//!   BT_NATIVE_KERNEL_HASHES "name:hash,…" — one per kernel: src/<name>.rs alone,
//!                           plus the bt_core sources it uses (`core_uses`):
//!                           all of them for `acct` and `book`, the option
//!                           model alone for `iv`, `riskline` and `paths`. A kernel is refused only when ITS
//!                           sources changed, so an edit to one kernel (or to
//!                           lib.rs, which only registers them) does not send
//!                           every other kernel to numpy.
use std::fs;
use std::path::{Path, PathBuf};

const CR: u8 = 13;

struct Fnv(u64);

impl Fnv {
    fn new() -> Self {
        Fnv(0xcbf2_9ce4_8422_2325)
    }
    fn feed(&mut self, bytes: &[u8]) {
        for &b in bytes {
            self.0 ^= u64::from(b);
            self.0 = self.0.wrapping_mul(0x0000_0100_0000_01b3);
        }
    }
    /// `<prefix><file name> 0x00 <bytes without CR> 0x00`
    fn file(&mut self, prefix: &str, path: &Path) {
        self.feed(prefix.as_bytes());
        self.feed(path.file_name().unwrap().to_string_lossy().as_bytes());
        self.feed(&[0]);
        let body: Vec<u8> = fs::read(path).expect("read").into_iter().filter(|&b| b != CR).collect();
        self.feed(&body);
        self.feed(&[0]);
    }
}

fn rs_files(dir: &str) -> Vec<PathBuf> {
    let mut v: Vec<PathBuf> = fs::read_dir(dir)
        .map(|rd| rd.filter_map(|e| e.ok()).map(|e| e.path()).collect())
        .unwrap_or_default();
    v.retain(|p| p.extension().is_some_and(|x| x == "rs"));
    v.sort();
    v
}

/// Which bt_core sources a kernel is built from; native_ext.py `_core_uses` is the same.
fn core_uses(kernel: &str, file: &Path) -> bool {
    match kernel {
        "acct" | "book" => true,
        "iv" | "riskline" | "paths" => file.file_name().is_some_and(|f| f == "option_model.rs"),
        _ => false,
    }
}

fn main() {
    println!("cargo:rerun-if-changed=src");
    println!("cargo:rerun-if-changed=../bt_core/src");
    let files = rs_files("src");
    let core_files = rs_files("../bt_core/src");
    for p in files.iter().chain(&core_files) {
        println!("cargo:rerun-if-changed={}", p.display());
    }

    let mut whole = Fnv::new();
    for p in &files {
        whole.file("", p);
    }
    for p in &core_files {
        whole.file("bt_core/", p);
    }
    println!("cargo:rustc-env=BT_NATIVE_SOURCE_HASH={:016x}", whole.0);

    let mut kernels = Vec::new();
    for p in &files {
        let name = p.file_stem().unwrap().to_string_lossy().to_string();
        if name == "lib" {
            continue;
        }
        let mut h = Fnv::new();
        h.file("", p);
        for c in core_files.iter().filter(|c| core_uses(&name, c)) {
            h.file("bt_core/", c);
        }
        kernels.push(format!("{name}:{:016x}", h.0));
    }
    println!("cargo:rustc-env=BT_NATIVE_KERNEL_HASHES={}", kernels.join(","));
}
