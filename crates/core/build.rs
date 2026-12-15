//! Link explicitly selected, trusted Rust sources at build time. A saved plan
//! never chooses a path and cannot cause a compilation or library load.
use std::{env, fs, path::PathBuf};

const DIR: &str = "OXIDE_PARSE_ALGORITHMS_DIR";

fn main() -> Result<(), Box<dyn std::error::Error>> {
    println!("cargo:rerun-if-env-changed={DIR}");
    println!("cargo:rerun-if-changed=build.rs");
    let mut modules = String::new();
    let mut entries = String::from(
        "static ALGORITHMS: &[Algorithm] = &[\n    Algorithm { name: \"weighted_stats_v1\", run: weighted_stats::run },\n",
    );
    if let Some(dir) = env::var_os(DIR) {
        let dir = PathBuf::from(dir);
        if !dir.is_absolute() {
            return Err(format!("{DIR} must be an absolute path to a trusted directory").into());
        }
        println!("cargo:rerun-if-changed={}", dir.display());
        let mut paths = Vec::new();
        for entry in fs::read_dir(&dir)? {
            let entry = entry?;
            if entry.file_type()?.is_file() && entry.path().extension().is_some_and(|ext| ext == "rs") {
                paths.push(entry.path());
            }
        }
        paths.sort();
        for (index, path) in paths.iter().enumerate() {
            let name = path
                .file_stem()
                .and_then(|s| s.to_str())
                .ok_or("invalid algorithm file name")?;
            if name == "weighted_stats_v1"
                || name.is_empty()
                || name.len() > 96
                || !name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
            {
                return Err(format!("reserved or invalid algorithm name: {name:?}").into());
            }
            let path = path.to_str().ok_or("algorithm path must be UTF-8")?;
            modules.push_str(&format!("#[path = {path:?}] mod custom_{index};\n"));
            entries.push_str(&format!(
                "    Algorithm {{ name: {name:?}, run: custom_{index}::run }},\n"
            ));
        }
    }
    let out = PathBuf::from(env::var("OUT_DIR")?).join("algorithms.rs");
    fs::write(out, format!("{modules}{entries}];\n"))?;
    Ok(())
}
