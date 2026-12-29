use std::{collections::BTreeMap, fs, path::Path};
use sha2::{Digest, Sha256};

fn collect(root: &Path, dir: &Path, files: &mut BTreeMap<String, String>) {
    for entry in fs::read_dir(dir).expect("run desktop/stage_ui.py first") {
        let entry = entry.unwrap();
        let path = entry.path();
        let kind = entry.file_type().unwrap();
        if kind.is_dir() {
            collect(root, &path, files);
            continue;
        }
        assert!(kind.is_file(), "unexpected resource link");
        let key = path.strip_prefix(root).unwrap().to_str().unwrap().replace('\\', "/");
        if key != "manifest.json" {
            let digest = Sha256::digest(fs::read(path).unwrap());
            files.insert(key, format!("{digest:x}"));
        }
    }
}

fn main() {
    let root = Path::new("../../.kilidown-tmp/desktop-ui");
    println!("cargo:rerun-if-changed={}", root.display());
    let mut files = BTreeMap::new();
    collect(root, root, &mut files);
    let manifest: serde_json::Value =
        serde_json::from_slice(&fs::read(root.join("manifest.json")).unwrap()).unwrap();
    assert_eq!(manifest["version"], 1);
    assert!(files.contains_key("index.html"));
    assert_eq!(manifest["sha256"], serde_json::json!(files), "restage the desktop UI");
    tauri_build::build()
}
