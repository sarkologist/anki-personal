// Copyright: Ankitects Pty Ltd and contributors
// License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

//! A native macOS shell for Anki: the existing `ts/` pages on the system
//! WebView, talking to an in-process Rust backend. See
//! `native-shell-port-plan.md`.

pub mod ankiconnect;
pub mod api;
pub mod app;
pub mod audio;
pub mod bench;
pub mod bridge;
pub mod browser;
pub mod browser_window;
pub mod card_layout;
pub mod card_text;
pub mod editor;
pub mod editor_window;
pub mod latex;
pub mod main_window;
pub mod menus;
pub mod pages;
pub mod paste;
pub mod pasteboard;
pub mod plugins;
pub mod preferences;
pub mod profile;
pub mod protocol;
pub mod reviewer;
pub mod screens;
pub mod settings;
pub mod shortcuts;
pub mod sync;
pub mod testchan;
pub mod theme;
pub mod webkit;
pub mod zoom;

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::Mutex;
use std::sync::RwLock;

use crate::api::Api;
use crate::bridge::Bridge;
use crate::pages::Pages;
use crate::profile::OpenError;
use crate::profile::ProfileLock;
use crate::profile::ProfilePaths;

struct OpenProfile {
    paths: ProfilePaths,
    lock: ProfileLock,
}

/// Handles one of the `mediasrv` endpoints that depend on UI state:
/// `(shell, webview label, request bytes) -> response bytes`.
pub type FrontendHandler =
    Box<dyn Fn(&Shell, &str, &[u8]) -> Result<Vec<u8>, String> + Send + Sync>;

/// `/_addons/<module>/<path>`: files in the old Anki's `addons21` folder
/// that an add-on allowed with `setWebExports` (as `mediasrv.py`).
#[derive(Default)]
pub struct AddonFiles {
    folder: RwLock<Option<PathBuf>>,
    exports: RwLock<HashMap<String, regex::Regex>>,
}

impl AddonFiles {
    pub fn set_folder(&self, folder: Option<PathBuf>) {
        *self.folder.write().unwrap() = folder;
        self.exports.write().unwrap().clear();
    }

    pub fn set_exports(&self, module: &str, pattern: &str) {
        // Python's re.fullmatch
        match regex::Regex::new(&format!("^(?:{pattern})$")) {
            Ok(re) => {
                self.exports.write().unwrap().insert(module.into(), re);
            }
            Err(err) => tracing::warn!(module, %err, "bad web exports pattern"),
        }
    }

    /// The add-on's folder and the path within it, if exported.
    pub fn resolve(&self, path: &str) -> Option<(PathBuf, String)> {
        let (module, rest) = path.split_once('/')?;
        let exports = self.exports.read().unwrap();
        if !exports.get(module)?.is_match(rest) {
            return None;
        }
        let folder = self.folder.read().unwrap().clone()?;
        Some((folder.join(module), rest.to_string()))
    }
}

/// State shared by the protocol handler, the bridge, AnkiConnect and the
/// windows.
pub struct Shell {
    pub api: Api,
    /// Bundled web assets (`out/qt/_aqt/data/web` in a dev build).
    pub web: PathBuf,
    pub pages: Pages,
    pub bridge: Bridge,
    /// The plugin host's backend calls hold this for reading; a full sync,
    /// which closes and reopens the collection, holds it for writing.
    pub plugin_gate: RwLock<()>,
    /// What add-ons serve under `/_addons/`.
    pub addon_files: AddonFiles,
    /// Night mode, for the pages the protocol serves.
    pub night: theme::Night,
    open: Mutex<Option<OpenProfile>>,
    frontend: RwLock<HashMap<String, FrontendHandler>>,
}

impl Shell {
    pub fn new(api: Api, web: PathBuf) -> Shell {
        Shell {
            api,
            web,
            pages: Pages::default(),
            bridge: Bridge::default(),
            plugin_gate: RwLock::new(()),
            addon_files: AddonFiles::default(),
            night: theme::Night::default(),
            open: Mutex::new(None),
            frontend: RwLock::new(HashMap::new()),
        }
    }

    pub fn open_profile(&self, paths: ProfilePaths) -> Result<(), OpenError> {
        let mut open = self.open.lock().unwrap();
        if open.as_ref().map(|o| &o.paths) == Some(&paths) {
            return Ok(());
        }
        if open.is_some() {
            return Err(OpenError::Other("another profile is open".into()));
        }
        let lock = ProfileLock::acquire(&paths)?;
        profile::check_not_open_elsewhere(&paths.collection())?;
        profile::open_collection(&self.api, &paths)?;
        tracing::info!(profile = paths.name, "collection open");
        *open = Some(OpenProfile { paths, lock });
        Ok(())
    }

    /// Close the open profile's collection, with a quick check and backup.
    pub fn close_profile(&self) -> Option<profile::CloseReport> {
        let OpenProfile { paths, lock } = self.open.lock().unwrap().take()?;
        match profile::close_collection(&self.api, &paths) {
            Ok(report) => {
                tracing::info!(?report, "collection closed");
                drop(lock);
                Some(report)
            }
            Err(err) => {
                tracing::error!(%err, "closing collection failed");
                // it may still be open: keep it from others until we exit
                std::mem::forget(lock);
                None
            }
        }
    }

    pub fn open_profile_paths(&self) -> Option<ProfilePaths> {
        self.open.lock().unwrap().as_ref().map(|o| o.paths.clone())
    }

    pub fn media_folder(&self) -> Option<PathBuf> {
        self.open.lock().unwrap().as_ref().map(|o| o.paths.media())
    }

    /// The periodic backup check; does nothing without an open profile.
    pub fn periodic_backup(&self) {
        let Some(paths) = self.open_profile_paths() else {
            return;
        };
        match profile::periodic_backup(&self.api, &paths) {
            Ok(true) => tracing::info!("periodic backup started"),
            Ok(false) => {}
            Err(err) => tracing::warn!(%err, "periodic backup failed"),
        }
    }

    pub fn register_frontend(
        &self,
        method: &str,
        handler: impl Fn(&Shell, &str, &[u8]) -> Result<Vec<u8>, String> + Send + Sync + 'static,
    ) {
        self.frontend
            .write()
            .unwrap()
            .insert(method.to_string(), Box::new(handler));
    }

    /// A UI-state endpoint (see `protocol::SHELL_POST_HANDLERS`).
    pub fn frontend(&self, label: &str, method: &str, input: &[u8]) -> Result<Vec<u8>, String> {
        match self.frontend.read().unwrap().get(method) {
            Some(handler) => handler(self, label, input),
            None => {
                tracing::warn!(method, label, "frontend endpoint not implemented yet");
                Err(format!("{method} is not available in the native shell yet"))
            }
        }
    }
}
