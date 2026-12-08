//! Stamps the build with a hash of every file in src/ so Python can tell a
//! build made from older source (`SOURCE_HASH` vs the checkout). FNV-1a 64 over
//! `<file name> 0x00 <bytes, CR dropped> 0x00` per .rs file, files sorted by
//! name, so a CRLF and an LF checkout agree; backend/native_ext.py computes the
//! same.
use std::fs;

const CR: u8 = 13;

fn main() {
    println!("cargo:rerun-if-changed=src");
    let mut files: Vec<_> = fs::read_dir("src")
        .expect("src/")
        .filter_map(|e| e.ok())
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|x| x == "rs"))
        .collect();
    files.sort();
    let mut h: u64 = 0xcbf2_9ce4_8422_2325;
    let mut feed = |b: u8| {
        h ^= u64::from(b);
        h = h.wrapping_mul(0x0000_0100_0000_01b3);
    };
    for path in files {
        println!("cargo:rerun-if-changed={}", path.display());
        for &b in path.file_name().unwrap().to_string_lossy().as_bytes() {
            feed(b);
        }
        feed(0);
        for &b in fs::read(&path).expect("read").iter().filter(|&&b| b != CR) {
            feed(b);
        }
        feed(0);
    }
    // bt_core (the accounting crate behind `acct`) is compiled into this build
    // too, so its sources are part of the stamp: "bt_core/<name>" after ours.
    println!("cargo:rerun-if-changed=../bt_core/src");
    let mut core_files: Vec<_> = fs::read_dir("../bt_core/src")
        .map(|rd| rd.filter_map(|e| e.ok()).map(|e| e.path()).collect())
        .unwrap_or_else(|_| Vec::new());
    core_files.retain(|p: &std::path::PathBuf| p.extension().is_some_and(|x| x == "rs"));
    core_files.sort();
    for path in core_files {
        println!("cargo:rerun-if-changed={}", path.display());
        for &b in b"bt_core/" {
            feed(b);
        }
        for &b in path.file_name().unwrap().to_string_lossy().as_bytes() {
            feed(b);
        }
        feed(0);
        for &b in fs::read(&path).expect("read").iter().filter(|&&b| b != CR) {
            feed(b);
        }
        feed(0);
    }
    println!("cargo:rustc-env=BT_NATIVE_SOURCE_HASH={h:016x}");
}
