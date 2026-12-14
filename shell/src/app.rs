// Copyright: Ankitects Pty Ltd and contributors
// License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

//! The Tauri app: windows, the `anki://` protocol, menus, timers, and the
//! profile lifecycle.

use std::collections::HashMap;
use std::path::Path;
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::Mutex;

use anyhow::Context;
use anyhow::Result;
use serde_json::json;
use serde_json::Value;
use tauri::AppHandle;
use tauri::Manager;
use tauri::RunEvent;
use tauri::WebviewUrl;
use tauri::WebviewWindowBuilder;

use crate::api::Api;
use crate::editor::Editors;
use crate::pages;
use crate::pages::WebviewKind;
use crate::profile::OpenError;
use crate::profile::ProfilePaths;
use crate::settings::Settings;
use crate::testchan;
use crate::Shell;

pub const MAIN: &str = "main";
pub const EDITOR: &str = "editor";
const EDITOR_SAVE_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(2);
/// How long the save may take while the page's bridge is busy (a paste
/// downloading images, a drop): its commands queue behind it.
const EDITOR_BUSY_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(90);

/// The token for `cmd`, sent back by webview `label` once it has saved.
pub fn pending_key(label: &str, cmd: &str) -> String {
    format!("{label}|{cmd}")
}

#[derive(Debug, Clone)]
pub struct Args {
    /// `--settings`; None means the live file, or the copy's own file on
    /// a run with `--anki-base` (see `settings_files`).
    pub settings: Option<PathBuf>,
    /// Overrides the settings' Anki base folder for this run.
    pub anki_base: Option<PathBuf>,
    pub profile: Option<String>,
    pub web: Option<PathBuf>,
    /// The AnkiConnect port; None means the add-on's setting (or 8765).
    pub ankiconnect_port: Option<u16>,
    pub ankiconnect: bool,
    pub import: bool,
    pub test: Option<testchan::TestRun>,
    pub bench: bool,
    pub geometry: Option<(f64, f64, f64, f64)>,
    /// Run without taking focus: no Dock icon, never activated, windows
    /// open unfocused. Implied by --test and --bench.
    pub background: bool,
    /// Sync on open and close even in the background (sync tests).
    pub auto_sync: bool,
}

impl Args {
    pub fn parse(mut it: impl Iterator<Item = String>) -> Result<Args> {
        let mut args = Args {
            settings: None,
            anki_base: None,
            profile: None,
            web: None,
            ankiconnect_port: None,
            ankiconnect: true,
            import: false,
            test: None,
            bench: false,
            geometry: None,
            background: false,
            auto_sync: false,
        };
        let mut test_script = None;
        let mut test_page = String::from("editor");
        let mut test_note = None;
        while let Some(flag) = it.next() {
            let mut value = || it.next().with_context(|| format!("{flag} needs a value"));
            match flag.as_str() {
                "--settings" => args.settings = Some(value()?.into()),
                "--anki-base" => args.anki_base = Some(value()?.into()),
                "--profile" => args.profile = Some(value()?),
                "--web" => args.web = Some(value()?.into()),
                "--ankiconnect-port" => {
                    let port: u16 = value()?.parse()?;
                    args.ankiconnect = port != 0;
                    args.ankiconnect_port = Some(port);
                }
                "--import" => args.import = true,
                "--test" => test_script = Some(PathBuf::from(value()?)),
                "--test-page" => test_page = value()?,
                "--test-note" => test_note = Some(value()?.parse()?),
                "--bench" => args.bench = true,
                "--background" => args.background = true,
                "--auto-sync" => args.auto_sync = true,
                "--geometry" => {
                    let v: Vec<f64> = value()?
                        .split(',')
                        .map(|p| p.trim().parse())
                        .collect::<Result<_, _>>()?;
                    anyhow::ensure!(v.len() == 4, "--geometry x,y,width,height");
                    args.geometry = Some((v[0], v[1], v[2], v[3]));
                }
                other => anyhow::bail!("unknown argument {other}"),
            }
        }
        args.background |= args.bench || test_script.is_some();
        if let Some(script) = test_script {
            args.test = Some(testchan::TestRun {
                script,
                page: test_page,
                note: test_note,
            });
        }
        Ok(args)
    }

    /// The settings for this run, and the file it saves them to.
    pub fn load_settings(&self) -> Result<(PathBuf, Settings)> {
        let live = dirs::data_dir()
            .context("no data dir")?
            .join("AnkiShell/settings.json");
        load_settings(
            self.settings.as_deref(),
            self.anki_base.as_deref(),
            &live,
            &crate::settings::default_anki_base(),
        )
    }
}

/// `--settings` is loaded and saved as given. Otherwise a run whose Anki
/// base is a copy (anything but the live folder, from `--anki-base` or the
/// saved settings) saves to `<copy>/AnkiShell/settings.json`, so its sync
/// logins and imports never reach the live file; until that file exists, it
/// starts from the live settings.
fn load_settings(
    explicit: Option<&Path>,
    anki_base: Option<&Path>,
    live: &Path,
    live_base: &Path,
) -> Result<(PathBuf, Settings)> {
    let load = |path: &Path| -> Result<Settings> {
        let mut settings = Settings::load(path)?;
        if let Some(base) = anki_base {
            settings.use_anki_base_for_this_run(base.to_path_buf());
        }
        Ok(settings)
    };
    if let Some(path) = explicit {
        return Ok((path.to_path_buf(), load(path)?));
    }
    let settings = load(live)?;
    let base = anki_base
        .map(Path::to_path_buf)
        .or_else(|| settings.anki_base.clone())
        .unwrap_or_else(|| live_base.to_path_buf());
    if crate::sync::same_folder(&base, live_base) {
        return Ok((live.to_path_buf(), settings));
    }
    let own = base.join("AnkiShell/settings.json");
    if !own.exists() {
        return Ok((own, settings));
    }
    let mut settings = Settings::load(&own)?;
    settings.use_anki_base_for_this_run(base);
    Ok((own, settings))
}

/// Bundled assets: `Resources/web` in the app bundle, else the dev build's
/// `out/qt/_aqt/data/web`.
fn find_web(args: &Args) -> Result<PathBuf> {
    if let Some(web) = &args.web {
        return Ok(web.clone());
    }
    let exe = std::env::current_exe()?;
    let bundled = exe
        .parent()
        .and_then(|p| p.parent())
        .map(|p| p.join("Resources/web"));
    let candidates = bundled.into_iter().chain([
        PathBuf::from("out/qt/_aqt/data/web"),
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../out/qt/_aqt/data/web"),
    ]);
    for dir in candidates {
        if dir.join("js/editor.js").exists() {
            return Ok(std::fs::canonicalize(dir)?);
        }
    }
    anyhow::bail!("web assets not found; build them with ./ninja shell or pass --web")
}

/// What an eval's result goes to (`evalWithCallback`): null if the page
/// went away, or the result isn't JSON. It's always answered: dropped
/// unanswered (the eval was never run), it gets null.
pub struct EvalResult(Option<Box<dyn FnOnce(Value) + Send>>);

impl EvalResult {
    pub fn new(f: impl FnOnce(Value) + Send + 'static) -> Self {
        EvalResult(Some(Box::new(f)))
    }

    pub fn answer(mut self, value: Value) {
        if let Some(f) = self.0.take() {
            f(value);
        }
    }
}

impl Drop for EvalResult {
    fn drop(&mut self) {
        if let Some(f) = self.0.take() {
            f(Value::Null);
        }
    }
}

enum Js {
    Plain(String),
    WithResult(String, EvalResult),
}

/// Evals for each webview, held until its page has sent `domDone`, as
/// `AnkiWebPage._queueAction` does.
#[derive(Default)]
pub struct Evals(Mutex<HashMap<String, (bool, Vec<Js>)>>);

impl Evals {
    pub fn reset(&self, label: &str) {
        self.0
            .lock()
            .unwrap()
            .insert(label.to_string(), (false, vec![]));
    }

    pub fn eval(&self, app: &AppHandle, label: &str, js: String) {
        self.queue(app, label, Js::Plain(js));
    }

    pub fn eval_with_result(&self, app: &AppHandle, label: &str, js: String, done: EvalResult) {
        self.queue(app, label, Js::WithResult(js, done));
    }

    fn queue(&self, app: &AppHandle, label: &str, js: Js) {
        let mut map = self.0.lock().unwrap();
        let entry = map.entry(label.to_string()).or_default();
        if entry.0 {
            run_queued(app, label, js);
        } else {
            entry.1.push(js);
        }
    }

    pub(crate) fn dom_done(&self, app: &AppHandle, label: &str) {
        let mut map = self.0.lock().unwrap();
        let entry = map.entry(label.to_string()).or_default();
        entry.0 = true;
        for js in entry.1.drain(..) {
            run_queued(app, label, js);
        }
    }
}

fn run_queued(app: &AppHandle, label: &str, js: Js) {
    match js {
        Js::Plain(js) => run_js(app, label, &js),
        Js::WithResult(js, done) => match app.get_webview_window(label) {
            Some(w) => {
                // in order with the plain evals: both go through the
                // event loop
                if let Err(err) = w.with_webview(move |webview| {
                    // SAFETY: inner() is the WKWebView, on the main thread
                    unsafe { crate::webkit::evaluate(webview.inner(), &js, done) }
                }) {
                    tracing::warn!(label, %err, "eval failed");
                }
            }
            None => {
                tracing::warn!(label, "eval on a closed webview");
                done.answer(Value::Null);
            }
        },
    }
}

fn run_js(app: &AppHandle, label: &str, js: &str) {
    match app.get_webview_window(label) {
        Some(w) => {
            if let Err(err) = w.eval(js) {
                tracing::warn!(label, %err, "eval failed");
            }
        }
        None => tracing::warn!(label, "eval on a closed webview"),
    }
}

/// App-level state the bridge handlers need besides [Shell].
pub struct Ui {
    pub shell: Arc<Shell>,
    pub app: AppHandle,
    pub evals: Evals,
    pub editors: Editors,
    pub settings_path: PathBuf,
    pub settings: Mutex<Settings>,
    pub geometry: Option<(f64, f64, f64, f64)>,
    pub background: bool,
    pub auto_sync_in_background: bool,
    /// A --test run: test scripts may send synthetic key presses.
    pub test_mode: bool,
    pub status: Mutex<String>,
    /// Set once the editor has been saved for quitting.
    pub exiting: std::sync::atomic::AtomicBool,
    pub exit_code: std::sync::atomic::AtomicI32,
    seq: std::sync::atomic::AtomicU64,
    pub main: crate::main_window::MainWindow,
    pub menus: Mutex<Option<crate::menus::Menus>>,
    /// Set once the close sync has run (or wasn't wanted).
    pub close_synced: std::sync::atomic::AtomicBool,
    pub plugins: crate::plugins::ui::Plugins,
    pub browser: crate::browser_window::BrowserUi,
    paste_trackers: Mutex<HashMap<String, Arc<crate::paste::InternalPaste>>>,
}

impl Ui {
    /// Open a window showing `html` (served via `legacyPageData`) or a
    /// SvelteKit `route`.
    pub fn open_window(
        &self,
        label: &str,
        title: &str,
        kind: WebviewKind,
        content: Content,
    ) -> Result<()> {
        // The main window's own pages get a fresh capability in their URL;
        // the document being replaced (the reviewer, with card JS) runs on
        // for a moment and must not get their API (see `protocol.rs`).
        let cap = (kind == WebviewKind::Main && matches!(content, Content::Route(_)))
            .then(|| data_encoding::BASE64URL_NOPAD.encode(&rand::random::<[u8; 16]>()));
        let url = match &content {
            Content::Html(_) => pages::legacy_page_url(label),
            Content::Route(route) => match &cap {
                Some(cap) => format!("{}{route}?{}={cap}", pages::ORIGIN, pages::CAP_PARAM),
                None => format!("{}{route}", pages::ORIGIN),
            },
        };
        self.shell.pages.set_with_cap(
            label,
            kind,
            match content {
                Content::Html(html) => Some(html),
                Content::Route(_) => None,
            },
            cap,
        );
        self.evals.reset(label);
        if let Some(window) = self.app.get_webview_window(label) {
            window.navigate(url.parse()?)?;
            return Ok(());
        }
        let (x, y, w, h) = self.geometry.unwrap_or((100.0, 100.0, 1100.0, 800.0));
        let mut builder =
            WebviewWindowBuilder::new(&self.app, label, WebviewUrl::CustomProtocol(url.parse()?))
                .title(title)
                .inner_size(w, h)
                .initialization_script_for_all_frames(crate::bridge::init_script())
                // runs for subframes too, so it can't open links itself; the
                // bridge script sends link clicks as openUrl
                .on_navigation(crate::protocol::allowed_navigation);
        if escape_closes(label) {
            builder =
                builder.initialization_script_for_all_frames(crate::bridge::ESCAPE_CLOSES_SCRIPT);
        }
        if label == MAIN {
            builder = builder
                .initialization_script_for_all_frames(crate::shortcuts::key_script(
                    &self.main.key_token,
                    self.test_mode,
                ))
                .initialization_script(crate::main_window::TOOLTIP_SCRIPT);
        }
        if self.geometry.is_some() {
            builder = builder.position(x, y);
        }
        if kind == WebviewKind::Editor {
            // drops go to the page, which sends external ones to the shell
            // (`editor_window`) and keeps drags between fields WebKit's
            builder = builder.disable_drag_drop_handler();
        }
        if self.background {
            builder = builder.focused(false);
        }
        let builder = builder.background_color(crate::theme::canvas(self.shell.night.get()));
        let window = builder.build()?;
        crate::theme::style_window(&window, self.shell.night.get());
        if label == MAIN {
            crate::zoom::apply(self);
        }
        if self.background {
            send_to_back(&window)?;
        }
        Ok(())
    }

    fn settings(&self) -> std::sync::MutexGuard<'_, Settings> {
        self.settings.lock().unwrap()
    }

    /// A small window for [crate::main_window::ask], in front of the main
    /// window.
    pub fn open_dialog_window(
        &self,
        label: &str,
        title: &str,
        html: String,
        height: f64,
    ) -> Result<()> {
        self.shell.pages.set(label, WebviewKind::Dialog, Some(html));
        self.evals.reset(label);
        let url = pages::legacy_page_url(label);
        let mut builder =
            WebviewWindowBuilder::new(&self.app, label, WebviewUrl::CustomProtocol(url.parse()?))
                .title(title)
                .inner_size(460.0, height.clamp(160.0, 600.0))
                .resizable(true)
                .minimizable(false)
                .initialization_script_for_all_frames(crate::bridge::init_script())
                .initialization_script_for_all_frames(crate::bridge::ESCAPE_CLOSES_SCRIPT)
                .on_navigation(crate::protocol::allowed_navigation);
        if let Some(main) = self.app.get_webview_window(MAIN) {
            if let (Ok(pos), Ok(size)) = (main.outer_position(), main.outer_size()) {
                let scale = main.scale_factor().unwrap_or(1.0);
                let x = pos.x as f64 / scale + (size.width as f64 / scale - 460.0) / 2.0;
                let y = pos.y as f64 / scale + 120.0;
                builder = builder.position(x, y);
            }
        }
        if self.background {
            builder = builder.focused(false);
        }
        let builder = builder.background_color(crate::theme::canvas(self.shell.night.get()));
        let window = builder.build()?;
        crate::theme::style_window(&window, self.shell.night.get());
        if self.background {
            send_to_back(&window)?;
        }
        Ok(())
    }

    /// A window showing `url` (an add-on's page), in front of the main
    /// window.
    pub fn open_url_window(
        &self,
        label: &str,
        title: &str,
        kind: WebviewKind,
        url: &str,
        size: (f64, f64),
    ) -> Result<()> {
        self.shell.pages.set(label, kind, None);
        self.open_sized_window(label, title, url, size)
    }

    /// A window of `html` (an add-on window's), in front of the main
    /// window.
    pub fn open_html_window(
        &self,
        label: &str,
        title: &str,
        kind: WebviewKind,
        html: String,
        size: (f64, f64),
    ) -> Result<()> {
        self.shell.pages.set(label, kind, Some(html));
        self.open_sized_window(label, title, &pages::legacy_page_url(label), size)
    }

    fn open_sized_window(
        &self,
        label: &str,
        title: &str,
        url: &str,
        (width, height): (f64, f64),
    ) -> Result<()> {
        self.evals.reset(label);
        if let Some(window) = self.app.get_webview_window(label) {
            window.navigate(url.parse()?)?;
            return Ok(());
        }
        let mut builder =
            WebviewWindowBuilder::new(&self.app, label, WebviewUrl::CustomProtocol(url.parse()?))
                .title(title)
                .inner_size(width, height)
                .initialization_script_for_all_frames(crate::bridge::init_script())
                .initialization_script_for_all_frames(crate::bridge::ESCAPE_CLOSES_SCRIPT)
                .on_navigation(crate::protocol::allowed_navigation);
        if self.background {
            builder = builder.focused(false);
        }
        let builder = builder.background_color(crate::theme::canvas(self.shell.night.get()));
        let window = builder.build()?;
        crate::theme::style_window(&window, self.shell.night.get());
        if self.background {
            send_to_back(&window)?;
        }
        Ok(())
    }

    pub fn save_settings_now(&self) {
        self.save_settings()
    }

    fn save_settings(&self) {
        if let Err(err) = self.settings().save(&self.settings_path) {
            tracing::error!(%err, "saving settings failed");
        }
    }

    pub fn reimport(&self) -> Result<()> {
        let mut settings = self.settings.lock().unwrap();
        settings.import_from_anki()?;
        settings.save(&self.settings_path)?;
        crate::latex::set_toolchain(settings.latex_toolchain());
        tracing::info!(
            profiles = settings.profiles.len(),
            "imported profiles from Anki"
        );
        drop(settings);
        crate::plugins::ui::latex_changed(self);
        Ok(())
    }

    /// Open the startup (or given) profile; on failure the home page shows
    /// why, with a retry.
    pub fn open_profile(&self, name: Option<&str>) {
        let (base, name) = {
            let settings = self.settings();
            let name = name
                .map(str::to_string)
                .or_else(|| settings.startup_profile().map(str::to_string));
            (settings.anki_base(), name)
        };
        let status = match name {
            None => "No profiles found. Use Profiles > Re-import from Anki.".to_string(),
            Some(name) => match self.shell.open_profile(ProfilePaths::new(&base, &name)) {
                Ok(()) => {
                    self.settings().last_profile = Some(name.clone());
                    self.save_settings();
                    String::new()
                }
                Err(err @ (OpenError::Locked(_) | OpenError::InUse(_))) => {
                    format!("Can't open \"{name}\": {err}")
                }
                Err(err) => format!("Opening \"{name}\" failed: {err}"),
            },
        };
        if !status.is_empty() {
            tracing::warn!(status, "no profile open");
        }
        *self.status.lock().unwrap() = status;
    }

    /// The deck browser, or the home page explaining why no profile is
    /// open.
    pub fn show_main(self: &Arc<Self>) -> Result<()> {
        if self.shell.open_profile_paths().is_some() {
            crate::main_window::show_deck_browser(self);
            return Ok(());
        }
        self.show_home()
    }

    pub fn show_home(&self) -> Result<()> {
        *self.main.state.lock().unwrap() = crate::main_window::MainState::Home;
        let html = home_html(self);
        self.open_window(MAIN, "Anki", WebviewKind::Main, Content::Html(html))
    }

    /// Show note `nid` in Edit Current, saving the shown note first.
    pub fn open_editor(self: &Arc<Self>, nid: i64) -> Result<()> {
        crate::editor_window::open_edit_current(self, nid, None)
    }

    /// Flush editor `label`'s pending (debounced) field save, then send
    /// `cmd` over the bridge, which keeps commands in order; as
    /// `Editor.call_after_note_saved`. If the page doesn't answer, `cmd`
    /// runs anyway after a timeout.
    pub fn after_saved(&self, label: &str, cmd: &str) {
        // a token per request, so a late timeout can't take a newer request
        let seq = self.seq.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
        let cmd = &format!("{cmd}:{seq}");
        let key = pending_key(label, cmd);
        self.shell.bridge.add_pending(key.clone());
        self.eval(
            label,
            format!(
                "(() => {{ try {{ saveNow(); }} catch (e) {{ console.error(e); }} \
                 pycmd({}); }})()",
                serde_json::to_string(cmd).unwrap()
            ),
        );
        let shell = self.shell.clone();
        let cmd = cmd.to_string();
        let label = label.to_string();
        std::thread::spawn(move || {
            std::thread::sleep(EDITOR_SAVE_TIMEOUT);
            let started = std::time::Instant::now();
            while shell.bridge.busy(&label) && started.elapsed() < EDITOR_BUSY_TIMEOUT {
                std::thread::sleep(std::time::Duration::from_millis(100));
            }
            if shell.bridge.take_pending(&key) {
                tracing::warn!(cmd, "editor save timed out; continuing");
                shell.bridge.add_pending(key);
                shell.bridge.dispatch(&shell, &label, &cmd);
            }
        });
    }

    /// What editor `label` knows about its fields' last copy or cut, for
    /// pasting it back unfiltered.
    pub fn paste_tracker(&self, label: &str) -> Arc<crate::paste::InternalPaste> {
        self.paste_trackers
            .lock()
            .unwrap()
            .entry(label.to_string())
            .or_default()
            .clone()
    }

    pub fn eval(&self, label: &str, js: String) {
        self.evals.eval(&self.app, label, js);
    }

    /// `evalWithCallback`: `done` gets the script's completion value.
    pub fn eval_with_result(&self, label: &str, js: String, done: EvalResult) {
        self.evals.eval_with_result(&self.app, label, js, done);
    }
}

/// Background (test and bench) windows: behind the user's windows, and still
/// rendering. WebKit stops animation frames in windows it thinks are covered,
/// so occlusion detection is turned off with WebKit SPI
/// (`_setWindowOcclusionDetectionEnabled:`, macOS 10.13+), if present.
/// Hidden pages (all of them while the screen is locked) also get their
/// timers throttled more the longer they stay hidden, which stalls test
/// scripts, so that's turned off too (WKPreferences SPI).
fn send_to_back(window: &tauri::WebviewWindow) -> tauri::Result<()> {
    let w = window.clone();
    // AppKit only on the main thread; callers may be on bridge threads
    window.run_on_main_thread(move || {
        if let Ok(ns_window) = w.ns_window() {
            // SAFETY: an NSWindow, on the main thread
            unsafe { objc::send(ns_window, "orderBack:", std::ptr::null_mut()) };
        }
    })?;
    window.with_webview(|webview| {
        let sel = "_setWindowOcclusionDetectionEnabled:";
        // SAFETY: inner() is the WKWebView
        unsafe {
            if objc::responds_to(webview.inner(), sel) {
                objc::send_bool(webview.inner(), sel, false);
            } else {
                tracing::warn!("can't disable occlusion detection; covered pages may stall");
            }
            let config = objc::send_id(webview.inner(), "configuration");
            let prefs = if config.is_null() {
                config
            } else {
                objc::send_id(config, "preferences")
            };
            for sel in [
                "_setHiddenPageDOMTimerThrottlingEnabled:",
                "_setHiddenPageDOMTimerThrottlingAutoIncreases:",
                "_setPageVisibilityBasedProcessSuppressionEnabled:",
            ] {
                if !prefs.is_null() && objc::responds_to(prefs, sel) {
                    objc::send_bool(prefs, sel, false);
                } else {
                    tracing::warn!(sel, "WebKit preference missing; hidden pages may stall");
                }
            }
        }
    })
}

/// Just enough of the Objective-C runtime for [send_to_back].
mod objc {
    use std::ffi::c_char;
    use std::ffi::c_void;
    use std::ffi::CString;

    #[link(name = "objc")]
    extern "C" {
        fn sel_registerName(name: *const c_char) -> *mut c_void;
        fn objc_msgSend();
    }

    unsafe fn sel(name: &str) -> *mut c_void {
        let name = CString::new(name).unwrap();
        sel_registerName(name.as_ptr())
    }

    pub unsafe fn responds_to(obj: *mut c_void, name: &str) -> bool {
        let f: unsafe extern "C" fn(*mut c_void, *mut c_void, *mut c_void) -> bool =
            std::mem::transmute(objc_msgSend as unsafe extern "C" fn());
        f(obj, sel("respondsToSelector:"), sel(name))
    }

    pub unsafe fn send_id(obj: *mut c_void, name: &str) -> *mut c_void {
        let f: unsafe extern "C" fn(*mut c_void, *mut c_void) -> *mut c_void =
            std::mem::transmute(objc_msgSend as unsafe extern "C" fn());
        f(obj, sel(name))
    }

    pub unsafe fn send(obj: *mut c_void, name: &str, arg: *mut c_void) {
        let f: unsafe extern "C" fn(*mut c_void, *mut c_void, *mut c_void) =
            std::mem::transmute(objc_msgSend as unsafe extern "C" fn());
        f(obj, sel(name), arg)
    }

    pub unsafe fn send_bool(obj: *mut c_void, name: &str, arg: bool) {
        let f: unsafe extern "C" fn(*mut c_void, *mut c_void, bool) =
            std::mem::transmute(objc_msgSend as unsafe extern "C" fn());
        f(obj, sel(name), arg)
    }
}

pub enum Content {
    Html(String),
    Route(String),
}

fn home_html(ui: &Ui) -> String {
    let status = ui.status.lock().unwrap().clone();
    let settings = ui.settings().clone();
    let body = match ui.shell.open_profile_paths() {
        Some(paths) => {
            let cards: anki_proto::search::SearchResponse = ui
                .shell
                .api
                .call(
                    "search_cards",
                    &anki_proto::search::SearchRequest {
                        search: String::new(),
                        order: None,
                    },
                )
                .unwrap_or_default();
            format!(
                "<h1>{}</h1><p>{} cards. Reviewing, the deck list and the browser \
                 come in later phases; use the old Anki for those.</p>\
                 <p><button onclick=\"pycmd('openDeckOptions')\">Deck options</button> \
                 <input id=nid placeholder=\"note id\" size=14> \
                 <button onclick=\"pycmd('openEditor:' + nid.value)\">Edit note</button></p>",
                htmlescape::encode_minimal(&paths.name),
                cards.ids.len()
            )
        }
        None => format!(
            "<h1>Anki</h1><p id=status>{}</p>\
             <p><button onclick=\"pycmd('retryOpen')\">Try again</button></p>",
            htmlescape::encode_minimal(&status)
        ),
    };
    let profiles: String = settings
        .profiles
        .iter()
        .map(|p| format!("<li>{}</li>", htmlescape::encode_minimal(&p.name)))
        .collect();
    pages::std_html(
        &ui.shell.web,
        &format!(
            "<div style=\"padding: 2em\">{body}<h3>Profiles</h3><ul>{profiles}</ul>\
             <p><button onclick=\"pycmd('reimportProfiles')\">Re-import profiles from \
             Anki</button></p></div>"
        ),
        &[],
        &[],
        true,
    )
}

fn register_bridge(ui: &Arc<Ui>) {
    let bridge = &ui.shell.bridge;
    let u = ui.clone();
    bridge.register("domDone", move |_, label, _| {
        u.evals.dom_done(&u.app, label);
        crate::main_window::dom_done(&u, label);
        crate::testchan::page_loaded(&u, label);
        Value::Null
    });
    // Escape in a window but the main one (`bridge::ESCAPE_CLOSES_SCRIPT`)
    let u = ui.clone();
    bridge.register("close", move |_, label, rest| {
        if rest.is_empty() && escape_closes(label) {
            if let Some(w) = u.app.get_webview_window(label) {
                let _ = w.close();
            }
        }
        Value::Null
    });
    let u = ui.clone();
    // the home page's buttons; card JS in the main window mustn't reach them
    bridge.register("reimportProfiles", move |_, label, _| {
        if !on_home_page(&u, label) {
            return Value::Null;
        }
        if let Err(err) = u.reimport() {
            *u.status.lock().unwrap() = format!("Re-import failed: {err:#}");
        }
        crate::theme::apply(&u, None);
        let _ = u.show_main();
        Value::Null
    });
    let u = ui.clone();
    bridge.register("retryOpen", move |_, label, _| {
        if !on_home_page(&u, label) {
            return Value::Null;
        }
        u.open_profile(None);
        crate::plugins::ui::start(&u);
        let _ = u.show_main();
        Value::Null
    });
    let u = ui.clone();
    bridge.register("openEditor", move |_, label, nid| {
        if !on_home_page(&u, label) {
            return json!(false);
        }
        match nid
            .trim()
            .parse()
            .map_err(anyhow::Error::from)
            .and_then(|nid| u.open_editor(nid))
        {
            Ok(()) => json!(true),
            Err(err) => {
                tracing::warn!(%err, "opening editor failed");
                json!(false)
            }
        }
    });
    let u = ui.clone();
    bridge.register("openDeckOptions", move |shell, label, _| {
        if !on_home_page(&u, label) {
            return Value::Null;
        }
        let did = current_deck_id(shell).unwrap_or(1);
        let _ = u.open_window(
            crate::main_window::DECK_OPTIONS,
            "Deck Options",
            WebviewKind::DeckOptions,
            Content::Route(format!("deck-options/{did}")),
        );
        Value::Null
    });
    bridge.register("openUrl", |_, _, url| {
        match url.parse::<tauri::Url>() {
            Ok(url) if ["http", "https", "mailto"].contains(&url.scheme()) => {
                let _ = std::process::Command::new("open").arg(url.as_str()).spawn();
            }
            _ => tracing::warn!(url, "not opening link"),
        }
        Value::Null
    });
    // deck options
    bridge.register("deckOptionsReady", |_, _, _| Value::Null);
    let u = ui.clone();
    ui.shell
        .register_frontend("deck_options_ready", move |_, _, _| {
            let _ = &u;
            Ok(vec![])
        });
    let u = ui.clone();
    ui.shell
        .register_frontend("deck_options_require_close", move |_, label, _| {
            if let Some(w) = u.app.get_webview_window(label) {
                let _ = w.close();
            }
            Ok(vec![])
        });
}

/// Whether Escape closes window `label`: not the main window, nor Deck
/// Options, whose close doesn't yet ask before discarding changes.
fn escape_closes(label: &str) -> bool {
    label != MAIN && label != crate::main_window::DECK_OPTIONS
}

/// The main window shows the home page (no reviewer, so no card JS).
fn on_home_page(ui: &Ui, label: &str) -> bool {
    label == MAIN && *ui.main.state.lock().unwrap() == crate::main_window::MainState::Home
}

fn current_deck_id(shell: &Shell) -> Option<i64> {
    let deck: anki_proto::decks::Deck = shell
        .api
        .call("get_current_deck", &anki_proto::generic::Empty {})
        .ok()?;
    Some(deck.id)
}

/// Test and bench runs create and edit notes, so they need a copy of the
/// profiles, not the live ones.
fn check_scratch_base(args: &Args, anki_base: &Path) -> Result<()> {
    if (args.test.is_some() || args.bench)
        && crate::sync::same_folder(anki_base, &crate::settings::default_anki_base())
    {
        anyhow::bail!(
            "--test and --bench change the collection; pass --anki-base with a copy of {}",
            anki_base.display()
        );
    }
    Ok(())
}

pub fn run(args: Args) -> Result<()> {
    let web = find_web(&args)?;
    let (settings_path, mut settings) = args.load_settings()?;
    check_scratch_base(&args, &settings.anki_base())?;
    if args.import || settings.profiles.is_empty() {
        if let Err(err) = settings.import_from_anki() {
            tracing::warn!("{err:#}");
        }
        settings.save(&settings_path)?;
    } else {
        match settings.import_theme_if_missing() {
            Ok(true) => settings.save(&settings_path)?,
            Ok(false) => {}
            Err(err) => tracing::warn!("{err:#}"),
        }
    }

    let shell = Arc::new(Shell::new(Api::new(vec!["en".into()])?, web));
    let protocol_shell = shell.clone();
    let mut tauri_app = tauri::Builder::default()
        .register_asynchronous_uri_scheme_protocol("anki", move |ctx, request, responder| {
            let shell = protocol_shell.clone();
            let label = ctx.webview_label().to_string();
            tauri::async_runtime::spawn_blocking(move || {
                responder.respond(crate::protocol::handle(&shell, &label, &request));
            });
        })
        .build(tauri::generate_context!())
        .context("starting Tauri")?;
    if args.background {
        // Test and bench windows mustn't take focus or keystrokes from the
        // user. tao activates the app at launch, which Prohibited turns into
        // a no-op; Ready then switches to Accessory so windows can show
        // (WebKit stops animation frames in windows that aren't on screen).
        tauri_app.set_activation_policy(tauri::ActivationPolicy::Prohibited);
    }
    let app = tauri_app.handle().clone();

    let ui = Arc::new(Ui {
        shell: shell.clone(),
        app: app.clone(),
        evals: Evals::default(),
        editors: Editors::default(),
        settings_path,
        settings: Mutex::new(settings),
        geometry: args.geometry,
        background: args.background,
        auto_sync_in_background: args.auto_sync,
        test_mode: args.test.is_some(),
        exiting: Default::default(),
        exit_code: Default::default(),
        seq: Default::default(),
        main: Default::default(),
        menus: Mutex::new(None),
        close_synced: Default::default(),
        status: Mutex::new(String::new()),
        plugins: crate::plugins::ui::Plugins::new(shell.clone()),
        browser: Default::default(),
        paste_trackers: Default::default(),
    });
    crate::latex::set_toolchain(ui.settings().latex_toolchain());
    crate::theme::apply(&ui, None);
    register_bridge(&ui);
    crate::editor_window::register(&ui);
    crate::browser_window::register(&ui);
    crate::plugins::ui::register(&ui);
    crate::main_window::register(&ui);
    crate::preferences::register(&ui);
    crate::screens::register(&ui);
    crate::card_layout::register(&ui);
    let (menu, menus) = crate::menus::build(&ui, &app)?;
    app.set_menu(menu)?;
    *ui.menus.lock().unwrap() = Some(menus);
    let u = ui.clone();
    app.on_menu_event(move |_, event| crate::menus::on_event(&u, event.id().as_ref()));

    ui.open_profile(args.profile.as_deref());
    crate::plugins::ui::start(&ui);
    crate::menus::refresh(&ui);
    if args.ankiconnect {
        let (config, port) = crate::ankiconnect::Config::for_anki_base(&ui.settings().anki_base());
        let port = args.ankiconnect_port.unwrap_or(port);
        crate::ankiconnect::spawn(shell.clone(), port, config);
    }
    let backup_shell = shell.clone();
    std::thread::spawn(move || loop {
        std::thread::sleep(crate::profile::BACKUP_CHECK_INTERVAL);
        backup_shell.periodic_backup();
    });

    if let Some(test) = &args.test {
        testchan::start(&ui, test.clone())?;
        if crate::main_window::wants_auto_sync(&ui) {
            crate::main_window::sync_now(&ui, None);
        }
    } else if args.bench {
        crate::bench::start(&ui)?;
    } else {
        ui.show_main()?;
        // sync on open (`maybe_auto_sync_on_open_close`), else just the
        // toolbar's sync indicator
        if crate::main_window::wants_auto_sync(&ui) {
            crate::main_window::sync_now(&ui, None);
        } else {
            crate::main_window::check_sync_status(&ui);
        }
    }

    let exit_shell = shell.clone();
    let exit_ui = ui.clone();
    let background = args.background;
    tauri_app.run(move |app, event| match event {
        RunEvent::Ready if background => {
            let _ = app.set_activation_policy(tauri::ActivationPolicy::Accessory);
            for window in app.webview_windows().values() {
                let _ = send_to_back(window);
            }
        }
        // save the editor's pending edits before it goes away
        RunEvent::WindowEvent {
            label,
            event: tauri::WindowEvent::CloseRequested { api, .. },
            ..
        } if crate::editor_window::is_editor(&label)
            && exit_ui.editors.session(&label).is_some() =>
        {
            api.prevent_close();
            crate::editor_window::close(&exit_ui, &label);
        }
        // the card layout asks before discarding changes
        RunEvent::WindowEvent {
            label,
            event: tauri::WindowEvent::CloseRequested { api, .. },
            ..
        } if label == crate::card_layout::LABEL
            && crate::card_layout::close_requested(&exit_ui) =>
        {
            api.prevent_close();
        }
        // Preferences saves what's being typed first
        RunEvent::WindowEvent {
            label,
            event: tauri::WindowEvent::CloseRequested { api, .. },
            ..
        } if label == crate::preferences::LABEL => {
            api.prevent_close();
            crate::preferences::close_requested(&exit_ui);
        }
        // closing the main window quits, once the editors are saved (or
        // the user keeps the Add window's input)
        RunEvent::WindowEvent {
            label,
            event: tauri::WindowEvent::CloseRequested { api, .. },
            ..
        } if label == MAIN && crate::editor_window::has_open_editors(&exit_ui) => {
            api.prevent_close();
            if !crate::editor_window::exit_requested(&exit_ui, 0) {
                app.exit(0);
            }
        }
        // the last window closed (Tauri exits on its own, with no code)
        // during a test that has no result yet: that's a failure
        RunEvent::ExitRequested {
            api, code: None, ..
        } if crate::testchan::exit_code_for_last_window(&exit_ui) != 0 => {
            api.prevent_exit();
            app.exit(3);
        }
        // Preferences saves what's being typed, then the exit goes on
        RunEvent::ExitRequested { api, code, .. }
            if crate::preferences::exit_requested(&exit_ui, code.unwrap_or(0)) =>
        {
            api.prevent_exit();
        }
        RunEvent::ExitRequested { api, code, .. }
            if crate::editor_window::exit_requested(&exit_ui, code.unwrap_or(0)) =>
        {
            api.prevent_exit();
        }
        // not in the middle of a sync (a full sync, or its prompt): quit
        // once it's over
        RunEvent::ExitRequested { api, .. } if crate::main_window::is_syncing(&exit_ui) => {
            api.prevent_exit();
            exit_ui
                .main
                .exit_after_sync
                .store(true, std::sync::atomic::Ordering::SeqCst);
        }
        // then sync on close, if enabled
        RunEvent::ExitRequested { api, code, .. }
            if !exit_ui
                .close_synced
                .swap(true, std::sync::atomic::Ordering::SeqCst)
                && exit_ui.shell.open_profile_paths().is_some()
                && crate::main_window::wants_auto_sync(&exit_ui) =>
        {
            api.prevent_exit();
            let code = code.unwrap_or(0);
            crate::main_window::sync_now(
                &exit_ui,
                Some(Box::new(move |ui| {
                    // may be called right away, on the main thread
                    let ui = ui.clone();
                    std::thread::spawn(move || {
                        crate::main_window::wait_for_media_sync(
                            &ui,
                            std::time::Duration::from_secs(60),
                        );
                        ui.app.exit(code);
                    });
                })),
            );
        }
        RunEvent::WindowEvent {
            label,
            event: tauri::WindowEvent::Focused(focused),
            ..
        } => crate::plugins::ui::window_focused(&exit_ui, &label, focused),
        // the system's appearance changed (or a forced one was applied)
        RunEvent::WindowEvent {
            event: tauri::WindowEvent::ThemeChanged(theme),
            ..
        } => crate::theme::system_changed(&exit_ui, theme == tauri::Theme::Dark),
        RunEvent::WindowEvent {
            label,
            event: tauri::WindowEvent::Destroyed,
            ..
        } => {
            if crate::editor_window::is_editor(&label) {
                crate::editor_window::destroyed(&exit_ui, &label);
            }
            if label.starts_with("dialog-") {
                crate::main_window::dialog_closed(&exit_ui, &label);
            }
            crate::plugins::ui::window_destroyed(&exit_ui, &label);
            exit_shell.pages.remove(&label);
            if label == MAIN || app.webview_windows().is_empty() {
                app.exit(crate::testchan::exit_code_for_last_window(&exit_ui));
            }
        }
        RunEvent::Exit => {
            crate::plugins::ui::stop(&exit_ui);
            exit_shell.close_profile();
        }
        _ => {}
    });
    Ok(())
}

#[cfg(test)]
mod test {
    use super::*;

    #[test]
    fn test_and_bench_runs_refuse_the_live_profiles() {
        let live = crate::settings::default_anki_base();
        let args = |extra: &[&str]| Args::parse(extra.iter().map(|s| s.to_string())).unwrap();
        assert!(check_scratch_base(&args(&["--test", "x.js"]), &live).is_err());
        assert!(check_scratch_base(&args(&["--bench"]), &live).is_err());
        assert!(check_scratch_base(&args(&["--test", "x.js"]), Path::new("/tmp/copy")).is_ok());
        assert!(check_scratch_base(&args(&[]), &live).is_ok());
    }

    /// A run on a copy that saves (a sync login, a re-import) must leave
    /// the live settings alone, and later runs on the copy must see it.
    #[test]
    fn a_run_on_a_copy_never_writes_the_live_settings() {
        let dir = tempfile::tempdir().unwrap();
        let live = dir.path().join("live/AnkiShell/settings.json");
        let live_base = dir.path().join("live/Anki2");
        let copy = dir.path().join("copy");
        std::fs::create_dir_all(&live_base).unwrap();
        std::fs::create_dir_all(&copy).unwrap();
        let mut start = Settings::default();
        start.profiles.push(crate::settings::Profile {
            name: "User 1".into(),
            sync: Default::default(),
        });
        start.profiles[0].sync.sync_key = Some("ankiweb-key".into());
        start.save(&live).unwrap();
        let before = std::fs::read_to_string(&live).unwrap();

        let run = || load_settings(None, Some(&copy), &live, &live_base).unwrap();
        let (path, mut settings) = run();
        assert_eq!(settings.profiles.len(), 1, "starts from the live settings");
        assert_eq!(settings.anki_base(), copy);
        let auth = crate::sync::SyncAuth {
            hkey: "loopback-key".into(),
            ..Default::default()
        };
        crate::sync::store_login(&mut settings.profiles[0].sync, "test", &auth);
        settings.save(&path).unwrap();
        assert_eq!(std::fs::read_to_string(&live).unwrap(), before);

        let (_, again) = run();
        assert_eq!(
            again.profiles[0].sync.sync_key.as_deref(),
            Some("loopback-key"),
            "the next run on the copy reads the copy's settings"
        );
        assert_eq!(again.anki_base(), copy);
    }

    /// A copy saved as the base (by an older run, or by hand) counts as a
    /// copy even without `--anki-base`.
    #[test]
    fn a_saved_copy_base_saves_to_the_copy() {
        let dir = tempfile::tempdir().unwrap();
        let live = dir.path().join("live/AnkiShell/settings.json");
        let live_base = dir.path().join("live/Anki2");
        let copy = dir.path().join("copy");
        std::fs::create_dir_all(&live_base).unwrap();
        std::fs::create_dir_all(&copy).unwrap();
        let mut start = Settings::default();
        start.anki_base = Some(copy.clone());
        start.save(&live).unwrap();
        let (path, _) = load_settings(None, None, &live, &live_base).unwrap();
        assert_eq!(path, copy.join("AnkiShell/settings.json"));
    }

    #[test]
    fn explicit_settings_and_the_live_base_use_the_given_file() {
        let dir = tempfile::tempdir().unwrap();
        let live = dir.path().join("live.json");
        let live_base = dir.path().join("Anki2");
        std::fs::create_dir_all(&live_base).unwrap();
        let given = dir.path().join("given.json");
        let copy = dir.path().join("copy");
        let (path, settings) = load_settings(Some(&given), Some(&copy), &live, &live_base).unwrap();
        assert_eq!((path, settings.anki_base()), (given, copy));
        let load = |base: Option<&Path>| load_settings(None, base, &live, &live_base).unwrap().0;
        assert_eq!(load(None), live);
        assert_eq!(load(Some(&live_base)), live);
        // the live folder by another name is still the live folder
        assert_eq!(load(Some(&live_base.join("../Anki2"))), live);
    }
}
