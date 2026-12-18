use std::{env, ffi::OsStr, path::Path, process::ExitCode};

#[derive(PartialEq, Eq)]
pub enum Mode {
    Viewer,
    Native,
    NativeDetached,
}

const NATIVE_SCOPE: &str = "droidpc-native-probe.scope";

pub fn run(mode: Mode) -> ExitCode {
    let native_probe = mode != Mode::Viewer;
    let detached = mode == Mode::NativeDetached;
    let root = match env::current_dir() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("Could not find repository directory: {error}");
            return ExitCode::FAILURE;
        }
    };
    let script = root.join("scripts/probe-android-init-selinux.sh");
    if native_probe
        && (!script.is_file()
            || (detached
                && !root
                    .join("scripts/start-native-probe-detached.sh")
                    .is_file()))
    {
        eprintln!("Run the native probe from the Droidpc repository root.");
        return ExitCode::FAILURE;
    }
    if !native_probe
        && (!script.is_file()
            || !Path::new("target/release/droidpc-window").is_file())
    {
        eprintln!(
            "Run from the repository root after: cargo build --release -p droidpc-cli -p droidpc-window"
        );
        return ExitCode::FAILURE;
    }
    #[cfg(unix)]
    {
        use std::{os::unix::process::CommandExt, process::Command};
        let cgroup_v2 = env::var("DROIDPC_CGROUP_V2").as_deref() == Ok("1");
        if detached && cgroup_v2 {
            eprintln!(
                "The detached native probe does not support DROIDPC_CGROUP_V2=1; unset it or launch in the foreground."
            );
            return ExitCode::FAILURE;
        }

        let image_env = [
            "DROIDPC_IMAGES_DIR",
            "DROIDPC_IMAGE_MANIFEST",
            "DROIDPC_IMAGE_MANIFEST_SHA256",
            "DROIDPC_NATIVE_VENDOR_PROFILE",
        ];
        let vendor_profile =
            env::var_os(image_env[3]).filter(|value| !value.is_empty());
        if let Some(profile) = vendor_profile {
            if !native_probe
                || (profile != "waydroid-20260428"
                    && profile != "waydroid-20261022")
            {
                eprintln!(
                    "Unknown profile or profile used without --native-probe."
                );
                return ExitCode::FAILURE;
            }
            if !env::var_os(image_env[0]).is_some_and(|value| !value.is_empty())
            {
                eprintln!(
                    "Set DROIDPC_IMAGES_DIR to the explicitly staged vendor comparison."
                );
                return ExitCode::FAILURE;
            }
        }
        if native_probe
            && image_env[1..3].iter().any(|key| {
                env::var_os(key).is_some_and(|value| !value.is_empty())
            })
        {
            eprintln!(
                "Native probe requires a built-in verified image pair, not a custom manifest."
            );
            return ExitCode::FAILURE;
        }
        let mut command = Command::new("sudo");
        command.args([
            "env",
            "DROIDPC_PROBE_HOST_CAPS=1",
            "DROIDPC_PROBE_WINDOW=1",
        ]);
        command.arg(format!("DROIDPC_NATIVE_PROBE={}", u8::from(native_probe)));
        if native_probe {
            let Some(display) = env::var_os("WAYLAND_DISPLAY")
                .filter(|value| !value.is_empty())
            else {
                eprintln!("Run the native probe from a Wayland session.");
                return ExitCode::FAILURE;
            };
            let mut assignment = std::ffi::OsString::from("WAYLAND_DISPLAY=");
            assignment.push(display);
            command.arg(assignment);
        }
        let network_default = if native_probe { "0" } else { "1" };
        command
            .arg(format!(
                "DROIDPC_WINDOW_FPS={}",
                env::var("DROIDPC_WINDOW_FPS").unwrap_or_else(|_| "60".into())
            ))
            .arg(format!(
                "DROIDPC_CAPTURE_SOURCE={}",
                env::var("DROIDPC_CAPTURE_SOURCE")
                    .unwrap_or_else(|_| "snapshot".into())
            ))
            .arg(format!(
                "DROIDPC_PROBE_NETWORK={}",
                env::var("DROIDPC_PROBE_NETWORK")
                    .unwrap_or_else(|_| network_default.into())
            ))
            .arg(format!(
                "DROIDPC_GRALLOC={}",
                env::var("DROIDPC_GRALLOC").unwrap_or_else(|_| "gbm".into())
            ));
        for key in image_env {
            if let Some(value) = env::var_os(key) {
                let mut assignment = std::ffi::OsString::from(key);
                assignment.push("=");
                assignment.push(value);
                command.arg(assignment);
            }
        }
        if detached {
            // Unlike a service spawned by systemd, a scope starts in
            // the caller's SELinux context. The fixed in-scope helper
            // detaches the worker from the terminal and sends logs to journald.
            command.args([
                "systemd-run",
                "--scope",
                "--unit",
                NATIVE_SCOPE,
                "--collect",
                "--property=KillMode=control-group",
                "--property=TimeoutStopSec=120s",
                "--setenv=SUDO_USER",
                "--setenv=DROIDPC_PROBE_HOST_CAPS",
                "--setenv=DROIDPC_PROBE_WINDOW",
                "--setenv=DROIDPC_NATIVE_PROBE",
                "--setenv=DROIDPC_PROBE_NETWORK",
                "--setenv=DROIDPC_GRALLOC",
                "--setenv=WAYLAND_DISPLAY",
            ]);
            for key in [image_env[0], image_env[3]] {
                if env::var_os(key).is_some() {
                    command.arg(format!("--setenv={key}"));
                }
            }
            command.args([
                "--",
                "/bin/sh",
                "./scripts/start-native-probe-detached.sh",
            ]);
        } else if cgroup_v2 {
            command.args([
                "DROIDPC_PROBE_CGROUP_V2=1",
                "systemd-run",
                "--scope",
                "--collect",
                "--property=Delegate=cpu memory pids",
                "--setenv=SUDO_USER",
                "--setenv=PATH",
                "--setenv=DROIDPC_PROBE_CGROUP_V2",
                "--setenv=DROIDPC_PROBE_HOST_CAPS",
                "--setenv=DROIDPC_PROBE_WINDOW",
                "--setenv=DROIDPC_WINDOW_FPS",
                "--setenv=DROIDPC_CAPTURE_SOURCE",
                "--setenv=DROIDPC_PROBE_NETWORK",
                "--setenv=DROIDPC_GRALLOC",
            ]);
            for key in image_env {
                if env::var_os(key).is_some() {
                    command.arg(format!("--setenv={key}"));
                }
            }
            if native_probe {
                command.args([
                    "--setenv=DROIDPC_NATIVE_PROBE",
                    "--setenv=WAYLAND_DISPLAY",
                ]);
            } else {
                command.arg(format!(
                    "--setenv=WAYLAND_DISPLAY={}",
                    env::var("WAYLAND_DISPLAY")
                        .unwrap_or_else(|_| "wayland-0".into())
                ));
            }
            command.arg("--").arg(&script);
        } else {
            command.arg(script);
        }
        let error = command.exec();
        eprintln!("Could not launch Android: {error}");
    }
    #[cfg(not(unix))]
    eprintln!("Android container launch requires Linux");
    ExitCode::FAILURE
}

pub fn session(action: &OsStr) -> ExitCode {
    use std::process::Command;
    let status = match action.to_str() {
        Some("status") => Command::new("systemctl")
            .args(["--no-pager", "status", NATIVE_SCOPE])
            .status(),
        Some("logs") => Command::new("sudo")
            .args([
                "journalctl",
                "--boot",
                "--no-pager",
                "--lines=80",
                "--unit",
                NATIVE_SCOPE,
            ])
            .status(),
        Some("stop") => Command::new("sudo")
            .args(["systemctl", "stop", NATIVE_SCOPE])
            .status(),
        _ => {
            eprintln!("Usage: droidpc-cli native-session status|logs|stop");
            return ExitCode::from(2);
        }
    };
    match status {
        Ok(status) => {
            match status.code().and_then(|code| u8::try_from(code).ok()) {
                Some(code) => ExitCode::from(code),
                None => ExitCode::FAILURE,
            }
        }
        Err(error) => {
            eprintln!("Could not manage the native probe scope: {error}");
            ExitCode::FAILURE
        }
    }
}
