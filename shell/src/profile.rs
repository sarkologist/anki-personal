// Copyright: Ankitects Pty Ltd and contributors
// License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

//! Opening and closing a profile's collection, and backups, the way
//! `aqt.main` and `aqt.profiles` do it. The shell uses the same profile
//! folders as the old Anki, so either can be used on a given day.

use std::fs::File;
use std::io::Write;
use std::os::fd::AsRawFd;
use std::path::Path;
use std::path::PathBuf;

use anki_proto::collection::CloseCollectionRequest;
use anki_proto::collection::CreateBackupRequest;
use anki_proto::collection::OpenCollectionRequest;
use anki_proto::generic::Empty;
use serde_json::json;
use serde_json::Value;

use crate::api::Api;
use crate::api::ApiError;

/// How often the periodic backup is checked (`aqt.main`: 5 minutes). The
/// backend decides whether enough time has passed since the last one.
pub const BACKUP_CHECK_INTERVAL: std::time::Duration = std::time::Duration::from_secs(5 * 60);

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProfilePaths {
    pub name: String,
    pub folder: PathBuf,
}

impl ProfilePaths {
    pub fn new(anki_base: &Path, name: &str) -> Self {
        ProfilePaths {
            name: name.to_string(),
            folder: anki_base.join(name),
        }
    }

    pub fn collection(&self) -> PathBuf {
        self.folder.join("collection.anki2")
    }

    pub fn media(&self) -> PathBuf {
        self.folder.join("collection.media")
    }

    pub fn media_db(&self) -> PathBuf {
        self.folder.join("collection.media.db2")
    }

    pub fn backups(&self) -> PathBuf {
        self.folder.join("backups")
    }

    /// See [ProfileLock].
    pub fn lock_file(&self) -> PathBuf {
        self.folder.join("shell.lock")
    }
}

/// Held while a shell has the profile open, so another copy of the shell
/// can't open it too: two processes writing one collection corrupt it.
///
/// SQLite's own lock doesn't cover this: it's free while a full sync has the
/// collection closed, and older builds lost it at their first backup. This
/// is an `flock` on a file of its own, which nothing else opens, and it
/// goes when the process does, however it ends.
#[derive(Debug)]
pub struct ProfileLock {
    _file: File,
}

impl ProfileLock {
    pub fn acquire(paths: &ProfilePaths) -> Result<ProfileLock, OpenError> {
        let other = |e: std::io::Error| OpenError::Other(format!("locking the profile: {e}"));
        std::fs::create_dir_all(&paths.folder).map_err(other)?;
        let path = paths.lock_file();
        let mut file = File::options()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(&path)
            .map_err(other)?;
        // SAFETY: a valid descriptor, owned by `file`
        if unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
            let err = std::io::Error::last_os_error();
            if err.raw_os_error() == Some(libc::EWOULDBLOCK) {
                let holder = std::fs::read_to_string(&path).unwrap_or_default();
                return Err(OpenError::InUse(describe_holder(&holder)));
            }
            return Err(other(err));
        }
        // who has it, for the message another copy shows
        let exe = std::env::current_exe().unwrap_or_default();
        file.set_len(0)
            .and_then(|()| writeln!(file, "{}\n{}", std::process::id(), exe.display()))
            .map_err(other)?;
        Ok(ProfileLock { _file: file })
    }
}

/// "/Applications/AnkiShell.app (process 123)", from a lock file's
/// "pid\nexecutable".
fn describe_holder(contents: &str) -> String {
    let mut lines = contents.lines();
    let (Some(pid), Some(exe)) = (lines.next(), lines.next()) else {
        return "another copy of the shell".into();
    };
    describe_process(pid, Path::new(exe))
}

fn describe_process(pid: impl std::fmt::Display, exe: &Path) -> String {
    let app = exe
        .ancestors()
        .find(|p| p.extension().is_some_and(|ext| ext == "app"))
        .unwrap_or(exe);
    format!("{} (process {pid})", app.display())
}

/// Refuse a collection that another process has open, whether or not it
/// holds a lock: an older shell (no [ProfileLock]) or the old Anki, either
/// of which may have lost SQLite's lock at its first backup.
pub fn check_not_open_elsewhere(path: &Path) -> Result<(), OpenError> {
    use std::os::unix::fs::MetadataExt;
    let Ok(meta) = std::fs::metadata(path) else {
        // not created yet
        return Ok(());
    };
    match processes_with_open(meta.dev() as u32, meta.ino()).first() {
        None => Ok(()),
        Some(&pid) => Err(OpenError::InUse(describe_process(pid, &process_path(pid)))),
    }
}

fn process_path(pid: i32) -> PathBuf {
    let mut buf = vec![0u8; libc::PROC_PIDPATHINFO_MAXSIZE as usize];
    // SAFETY: the buffer is as large as we say
    let len = unsafe { libc::proc_pidpath(pid, buf.as_mut_ptr().cast(), buf.len() as u32) };
    buf.truncate(len.max(0) as usize);
    PathBuf::from(String::from_utf8_lossy(&buf).into_owned())
}

/// The other processes (of this user) with the file (device, inode) open,
/// as `lsof` finds them, but in a few milliseconds.
fn processes_with_open(dev: u32, ino: u64) -> Vec<i32> {
    // <sys/proc_info.h>: PROC_PIDFDVNODEINFO's struct vnode_fdinfo, and
    // where its vi_stat.vst_dev and vst_ino are
    const PROC_PIDFDVNODEINFO: libc::c_int = 1;
    const VNODE_FDINFO_SIZE: usize = 176;
    const DEV: usize = 24;
    const INO: usize = 32;

    let me = std::process::id() as i32;
    let mut found = vec![];
    for pid in all_pids() {
        if pid == me || pid == 0 {
            continue;
        }
        for fd in vnode_fds(pid) {
            let mut info = [0u8; VNODE_FDINFO_SIZE];
            // SAFETY: the buffer is as large as we say
            let len = unsafe {
                libc::proc_pidfdinfo(
                    pid,
                    fd,
                    PROC_PIDFDVNODEINFO,
                    info.as_mut_ptr().cast(),
                    info.len() as libc::c_int,
                )
            };
            if len as usize != VNODE_FDINFO_SIZE {
                continue;
            }
            let fd_dev = u32::from_ne_bytes(info[DEV..DEV + 4].try_into().unwrap());
            let fd_ino = u64::from_ne_bytes(info[INO..INO + 8].try_into().unwrap());
            if (fd_dev, fd_ino) == (dev, ino) {
                found.push(pid);
                break;
            }
        }
    }
    found
}

fn all_pids() -> Vec<i32> {
    // SAFETY: a null buffer asks for the count
    let count = unsafe { libc::proc_listallpids(std::ptr::null_mut(), 0) };
    let mut pids = vec![0i32; count.max(0) as usize + 64];
    let bytes = (pids.len() * std::mem::size_of::<i32>()) as libc::c_int;
    // SAFETY: the buffer is as large as we say; returns a count of pids
    let n = unsafe { libc::proc_listallpids(pids.as_mut_ptr().cast(), bytes) };
    pids.truncate(n.max(0) as usize);
    pids
}

/// The descriptors of `pid` that are files; none if we may not look.
fn vnode_fds(pid: i32) -> Vec<i32> {
    // SAFETY: a null buffer asks for the size needed
    let size =
        unsafe { libc::proc_pidinfo(pid, libc::PROC_PIDLISTFDS, 0, std::ptr::null_mut(), 0) };
    if size <= 0 {
        return vec![];
    }
    let entry = std::mem::size_of::<libc::proc_fdinfo>();
    // room for a few opened meanwhile
    let mut fds: Vec<libc::proc_fdinfo> = Vec::with_capacity(size as usize / entry + 16);
    let capacity = (fds.capacity() * entry) as libc::c_int;
    // SAFETY: the buffer has room for `capacity` bytes, and the call
    // returns how many it filled
    let filled = unsafe {
        libc::proc_pidinfo(
            pid,
            libc::PROC_PIDLISTFDS,
            0,
            fds.as_mut_ptr().cast(),
            capacity,
        )
    };
    if filled <= 0 {
        return vec![];
    }
    // SAFETY: the kernel initialised this many entries
    unsafe { fds.set_len(filled as usize / entry) };
    fds.iter()
        .filter(|fd| fd.proc_fdtype == libc::PROX_FDTYPE_VNODE as u32)
        .map(|fd| fd.proc_fd)
        .collect()
}

#[derive(Debug)]
pub enum OpenError {
    /// The old Anki (or a media sync) has the collection open: rslib opens
    /// SQLite in exclusive locking mode.
    Locked(String),
    /// Another copy of the shell has the profile open; who.
    InUse(String),
    Other(String),
}

impl std::fmt::Display for OpenError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            OpenError::Locked(msg) => write!(
                f,
                "{msg} Close the profile in the other Anki first, then try again."
            ),
            OpenError::InUse(holder) => write!(
                f,
                "{holder} already has this profile open. Close it there first, then try again."
            ),
            OpenError::Other(msg) => f.write_str(msg),
        }
    }
}

impl std::error::Error for OpenError {}

impl From<ApiError> for OpenError {
    fn from(err: ApiError) -> Self {
        if err.is_db_locked() {
            OpenError::Locked(err.message)
        } else {
            OpenError::Other(err.message)
        }
    }
}

pub fn open_collection(api: &Api, paths: &ProfilePaths) -> Result<(), OpenError> {
    std::fs::create_dir_all(paths.media())
        .map_err(|e| OpenError::Other(format!("creating media folder: {e}")))?;
    let _: Empty = api.call(
        "open_collection",
        &OpenCollectionRequest {
            collection_path: paths.collection().to_string_lossy().into(),
            media_folder_path: paths.media().to_string_lossy().into(),
            media_db_path: paths.media_db().to_string_lossy().into(),
        },
    )?;
    Ok(())
}

/// A backup if the configured interval has passed and the collection
/// changed (`aqt.main.on_periodic_backup_timer`). Returns whether one was
/// made.
pub fn periodic_backup(api: &Api, paths: &ProfilePaths) -> Result<bool, ApiError> {
    create_backup(api, paths, false)
}

fn create_backup(api: &Api, paths: &ProfilePaths, force: bool) -> Result<bool, ApiError> {
    std::fs::create_dir_all(paths.backups()).map_err(|e| ApiError {
        kind: -1,
        message: format!("creating backup folder: {e}"),
    })?;
    let created: anki_proto::generic::Bool = api.call(
        "create_backup",
        &CreateBackupRequest {
            backup_folder: paths.backups().to_string_lossy().into(),
            force,
            wait_for_completion: false,
        },
    )?;
    Ok(created.val)
}

#[derive(Debug, Default, PartialEq, Eq)]
pub struct CloseReport {
    pub corrupt: bool,
    pub backed_up: bool,
}

/// `aqt.main._unloadCollection`: a quick check, a (throttled) backup unless
/// the check failed, then close and wait for the backup to finish.
pub fn close_collection(api: &Api, paths: &ProfilePaths) -> Result<CloseReport, ApiError> {
    let mut report = CloseReport::default();
    let check = api.db_command(&json!({
        "kind": "query",
        "sql": "pragma quick_check",
        "args": [],
        "first_row_only": true,
    }));
    report.corrupt = !matches!(&check, Ok(Value::Array(rows))
        if rows.first().and_then(|r| r.get(0)).and_then(Value::as_str) == Some("ok"));
    if !report.corrupt {
        match create_backup(api, paths, false) {
            Ok(created) => report.backed_up = created,
            Err(err) => tracing::warn!(%err, "backup on close failed"),
        }
    } else {
        tracing::error!(?check, "quick check failed; skipping backup");
    }
    let _: Empty = api.call(
        "close_collection",
        &CloseCollectionRequest {
            downgrade_to_schema11: false,
        },
    )?;
    let _: Empty = api.call("await_backup_completion", &Empty {})?;
    Ok(report)
}

#[cfg(test)]
mod test {
    use super::*;

    fn temp_profile() -> (tempfile::TempDir, ProfilePaths) {
        let dir = tempfile::tempdir().unwrap();
        let paths = ProfilePaths::new(dir.path(), "User 1");
        std::fs::create_dir_all(&paths.folder).unwrap();
        (dir, paths)
    }

    #[test]
    fn second_open_reports_the_lock() {
        let (_dir, paths) = temp_profile();
        let first = Api::new(vec!["en".into()]).unwrap();
        open_collection(&first, &paths).unwrap();

        let second = Api::new(vec!["en".into()]).unwrap();
        let err = open_collection(&second, &paths).unwrap_err();
        assert!(matches!(err, OpenError::Locked(_)), "{err:?}");
        assert!(err.to_string().contains("other Anki"), "{err}");

        close_collection(&first, &paths).unwrap();
        open_collection(&second, &paths).unwrap();
    }

    /// Run as a child of `another_process_can_not_open_it`: open the
    /// profile in `HOLD_PROFILE`, say how that went, and keep it open until
    /// stdin closes.
    #[test]
    fn hold_profile_in_child() {
        let Ok(folder) = std::env::var("HOLD_PROFILE") else {
            return;
        };
        let folder = PathBuf::from(folder);
        let paths = ProfilePaths::new(folder.parent().unwrap(), "User 1");
        let api = Api::new(vec!["en".into()]).unwrap();
        // like a build that lost SQLite's lock: the file open, nothing locked
        let _plain = std::env::var("HOLD_PLAIN")
            .is_ok()
            .then(|| File::open(paths.collection()).unwrap());
        let opened = if _plain.is_some() {
            Ok(())
        } else {
            open_collection(&api, &paths)
        };
        match opened {
            Ok(()) => println!("HOLD:opened"),
            Err(OpenError::Locked(_)) => println!("HOLD:locked"),
            Err(err) => println!("HOLD:error {err}"),
        }
        use std::io::Read;
        let _ = std::io::stdin().read_to_end(&mut Vec::new());
    }

    /// Another process holding `paths` open; its status is how its open
    /// went: opened, locked or an error.
    struct Holder {
        child: std::process::Child,
        status: String,
    }

    impl Holder {
        fn spawn(paths: &ProfilePaths) -> Holder {
            Self::spawn_with(paths, &[])
        }

        fn spawn_with(paths: &ProfilePaths, env: &[(&str, &str)]) -> Holder {
            use std::io::BufRead;
            let mut child = std::process::Command::new(std::env::current_exe().unwrap())
                .args([
                    "--exact",
                    "profile::test::hold_profile_in_child",
                    "--nocapture",
                ])
                .env("HOLD_PROFILE", &paths.folder)
                .envs(env.iter().copied())
                .stdin(std::process::Stdio::piped())
                .stdout(std::process::Stdio::piped())
                .spawn()
                .unwrap();
            let mut stdout = std::io::BufReader::new(child.stdout.take().unwrap());
            let mut status = None;
            let mut line = String::new();
            while status.is_none() && stdout.read_line(&mut line).unwrap() > 0 {
                // single-threaded, libtest puts the test's name on the same line
                status = line
                    .split_once("HOLD:")
                    .map(|(_, status)| status.trim().to_string());
                line.clear();
            }
            // drain the rest, so the child's test harness can finish
            std::thread::spawn(move || std::io::copy(&mut stdout, &mut std::io::sink()));
            Holder {
                child,
                status: status.unwrap(),
            }
        }

        fn finish(mut self) -> String {
            drop(self.child.stdin.take());
            self.child.wait().unwrap();
            self.status
        }
    }

    #[test]
    fn another_process_can_not_open_it() {
        let (_dir, paths) = temp_profile();
        let api = Api::new(vec!["en".into()]).unwrap();
        open_collection(&api, &paths).unwrap();

        assert_eq!(Holder::spawn(&paths).finish(), "locked");
        close_collection(&api, &paths).unwrap();
    }

    /// A backup reads the collection file through a descriptor of its own;
    /// closing that must not release SQLite's lock, which is a POSIX lock and
    /// so belongs to the whole process.
    #[test]
    fn another_process_can_not_open_it_after_a_backup() {
        let (_dir, paths) = temp_profile();
        let api = Api::new(vec!["en".into()]).unwrap();
        open_collection(&api, &paths).unwrap();
        assert!(create_backup(&api, &paths, true).unwrap());
        let _: Empty = api.call("await_backup_completion", &Empty {}).unwrap();

        assert_eq!(Holder::spawn(&paths).finish(), "locked");
        close_collection(&api, &paths).unwrap();
    }

    #[test]
    fn the_holder_is_named_by_its_app() {
        assert_eq!(
            describe_holder("123\n/Applications/AnkiShell.app/Contents/MacOS/anki-shell\n"),
            "/Applications/AnkiShell.app (process 123)"
        );
        assert_eq!(
            describe_holder("9\n/src/target/debug/anki-shell\n"),
            "/src/target/debug/anki-shell (process 9)"
        );
        assert_eq!(describe_holder(""), "another copy of the shell");
    }

    fn shell() -> crate::Shell {
        crate::Shell::new(Api::new(vec!["en".into()]).unwrap(), PathBuf::new())
    }

    #[test]
    fn a_second_shell_is_refused_while_the_first_has_the_profile() {
        let (_dir, paths) = temp_profile();
        let first = shell();
        first.open_profile(paths.clone()).unwrap();
        // a full sync closes the collection in the backend for a while
        let _: Empty = first
            .api
            .call(
                "close_collection",
                &CloseCollectionRequest {
                    downgrade_to_schema11: false,
                },
            )
            .unwrap();

        let second = shell();
        let err = second.open_profile(paths.clone()).unwrap_err();
        assert!(matches!(err, OpenError::InUse(_)), "{err:?}");
        let pid = std::process::id().to_string();
        assert!(err.to_string().contains(&pid), "{err}");

        open_collection(&first.api, &paths).unwrap();
        first.close_profile().unwrap();
        second.open_profile(paths.clone()).unwrap();
        second.close_profile().unwrap();
    }

    /// An older shell, or the old Anki, that has lost SQLite's lock (and
    /// takes no profile lock) still keeps the shell out.
    #[test]
    fn a_process_with_the_file_open_keeps_the_shell_out() {
        let (_dir, paths) = temp_profile();
        let api = Api::new(vec!["en".into()]).unwrap();
        open_collection(&api, &paths).unwrap();
        close_collection(&api, &paths).unwrap();

        let holder = Holder::spawn_with(&paths, &[("HOLD_PLAIN", "1")]);
        assert_eq!(holder.status, "opened");
        let pid = holder.child.id().to_string();
        let shell = shell();
        let err = shell.open_profile(paths.clone()).unwrap_err();
        assert!(matches!(err, OpenError::InUse(_)), "{err:?}");
        assert!(err.to_string().contains(&pid), "{err}");
        // and it leaves the profile lock free
        holder.finish();
        shell.open_profile(paths).unwrap();
        shell.close_profile().unwrap();
    }

    #[test]
    fn closing_another_profile_keeps_nothing_locked() {
        let (dir, paths) = temp_profile();
        let other = ProfilePaths::new(dir.path(), "User 2");
        let shell = shell();
        shell.open_profile(paths.clone()).unwrap();
        shell.close_profile().unwrap();
        shell.open_profile(other).unwrap();
        shell.close_profile().unwrap();
        // and the first can be opened again, here or elsewhere
        let again = self::shell();
        again.open_profile(paths).unwrap();
        again.close_profile().unwrap();
    }

    #[test]
    fn close_runs_a_quick_check_and_backs_up() {
        let (_dir, paths) = temp_profile();
        let api = Api::new(vec!["en".into()]).unwrap();
        open_collection(&api, &paths).unwrap();
        // a change, so there's something to back up
        api.db_command(&json!({"kind": "begin"})).unwrap();
        api.db_command(&json!({
            "kind": "query",
            "sql": "update col set mod = mod + 1",
            "args": [],
            "first_row_only": false,
        }))
        .unwrap();
        api.db_command(&json!({"kind": "commit"})).unwrap();

        let report = close_collection(&api, &paths).unwrap();
        assert_eq!(
            report,
            CloseReport {
                corrupt: false,
                backed_up: true
            }
        );
        let backups: Vec<_> = std::fs::read_dir(paths.backups()).unwrap().collect();
        assert_eq!(backups.len(), 1);
    }

    #[test]
    fn periodic_backup_is_throttled_by_the_backend() {
        let (_dir, paths) = temp_profile();
        let api = Api::new(vec!["en".into()]).unwrap();
        open_collection(&api, &paths).unwrap();
        assert!(periodic_backup(&api, &paths).unwrap());
        let _: Empty = api.call("await_backup_completion", &Empty {}).unwrap();
        // too soon for another
        assert!(!periodic_backup(&api, &paths).unwrap());
        close_collection(&api, &paths).unwrap();
    }
}
