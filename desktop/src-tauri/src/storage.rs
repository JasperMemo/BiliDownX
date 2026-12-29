use std::{
    env,
    fs::{self, File, OpenOptions},
    io::{self, Write},
    path::{Component, Path, PathBuf},
};

use rfd::FileDialog;

fn invalid() -> io::Error {
    io::Error::other("Invalid storage location")
}

#[cfg(windows)]
fn volume(path: &Path) -> io::Result<()> {
    use std::{os::windows::ffi::OsStrExt, path::Prefix, ptr::null_mut};
    use windows_sys::Win32::Storage::FileSystem::{
        GetDriveTypeW, GetVolumeInformationW, GetVolumeNameForVolumeMountPointW,
    };

    let Some(Component::Prefix(prefix)) = path.components().next() else {
        return Err(invalid());
    };
    let Prefix::Disk(letter) = prefix.kind() else {
        return Err(invalid());
    };
    if !letter.is_ascii_alphabetic() || letter.eq_ignore_ascii_case(&b'C') {
        return Err(invalid());
    }
    let root: Vec<u16> = path.ancestors().last().ok_or_else(invalid)?
        .as_os_str().encode_wide().chain([0]).collect();
    let system: Vec<u16> = "C:\\\0".encode_utf16().collect();
    let mut fs_name = [0u16; 32];
    let mut selected = [0u16; 64];
    let mut excluded = [0u16; 64];
    // Each drive-root string is NUL terminated and each length is in UTF-16 units.
    unsafe {
        if GetDriveTypeW(root.as_ptr()) != 3
            || GetVolumeNameForVolumeMountPointW(root.as_ptr(), selected.as_mut_ptr(), 64) == 0
            || GetVolumeNameForVolumeMountPointW(system.as_ptr(), excluded.as_mut_ptr(), 64) == 0
            || selected == excluded
            || GetVolumeInformationW(root.as_ptr(), null_mut(), 0, null_mut(), null_mut(),
                null_mut(), fs_name.as_mut_ptr(), 32) == 0
            || !fs_name.starts_with(&[78, 84, 70, 83, 0]) // NTFS
        {
            return Err(invalid());
        }
    }
    Ok(())
}

pub fn validate(path: &Path) -> io::Result<()> {
    if !path.is_absolute() || path.components().any(|c| c == Component::ParentDir) {
        return Err(invalid());
    }
    #[cfg(windows)]
    volume(path)?;
    for ancestor in path.ancestors() {
        let metadata = match ancestor.symlink_metadata() {
            Ok(metadata) => metadata,
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            Err(e) => return Err(e),
        };
        if metadata.is_symlink() {
            return Err(invalid());
        }
        #[cfg(windows)]
        {
            use std::os::windows::fs::MetadataExt;
            if metadata.file_attributes() & 0x400 != 0 {
                return Err(invalid());
            }
            if metadata.is_file() {
                use std::os::windows::io::AsRawHandle;
                use windows_sys::Win32::Storage::FileSystem::{
                    GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION,
                };
                let file = File::open(ancestor)?;
                let mut info = BY_HANDLE_FILE_INFORMATION::default();
                if unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut info) } == 0
                    || info.nNumberOfLinks != 1 {
                    return Err(invalid());
                }
            }
        }
    }
    Ok(())
}

fn directory(path: &Path) -> io::Result<()> {
    validate(path)?;
    fs::create_dir_all(path)?;
    validate(path)
}

pub struct Storage {
    pub udf: PathBuf,
    pub install: PathBuf,
    pub lock: File,
}

pub fn prepare() -> io::Result<Storage> {
    let exe = env::current_exe()?;
    validate(&exe)?;
    let install = exe.parent().ok_or_else(invalid)?.to_owned();
    let root = FileDialog::new().set_title("选择 Kilidown 数据目录（Windows 请选择非 C 盘固定 NTFS 卷）")
        .pick_folder().ok_or_else(invalid)?;
    validate(&root)?;
    if fs2::available_space(&root)? < 64 * 1024 * 1024 {
        return Err(invalid());
    }
    let state = root.join("state");
    let tmp = root.join("tmp");
    let udf = root.join("webview");
    let downloads = root.join("downloads");
    directory(&state)?;
    let lock_path = state.join("desktop.lock");
    validate(&lock_path)?;
    let lock = OpenOptions::new().create(true).truncate(false).read(true).write(true).open(lock_path)?;
    fs2::FileExt::try_lock_exclusive(&lock)?;
    for dir in [&tmp, &udf, &downloads, &root.join("logs")] {
        directory(dir)?;
    }
    let config = state.join("config.toml");
    validate(&config)?;
    if config.try_exists()? {
        let text = fs::read_to_string(&config)?;
        let parsed: toml::Table = text.trim_start_matches('\u{feff}').parse().map_err(|_| invalid())?;
        let roots = parsed.get("roots").and_then(toml::Value::as_table).ok_or_else(invalid)?;
        if !roots.contains_key("default") {
            return Err(invalid());
        }
        for target in roots.values() {
            let path = Path::new(target.as_str().ok_or_else(invalid)?);
            validate(path)?;
            if !path.is_dir() {
                return Err(invalid());
            }
        }
    } else {
        let default = toml::Value::String(downloads.to_str().ok_or_else(invalid)?.to_owned());
        writeln!(File::create_new(config)?, "[roots]\ndefault = {default}")?;
    }
    env::set_current_dir(&root)?;
    for name in ["TEMP", "TMP", "TMPDIR", "SQLITE_TMPDIR", "XDG_CACHE_HOME", "UV_CACHE_DIR"] {
        env::set_var(name, &tmp);
    }
    for name in ["APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"] {
        env::set_var(name, &state);
    }
    env::set_var("KILIDOWN_HOME", state);
    env::set_var("WEBVIEW2_USER_DATA_FOLDER", &udf);
    env::remove_var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS");
    Ok(Storage { udf, install, lock })
}
