use std::{env, path::Path, process::ExitCode};

pub fn run(native_probe: bool) -> ExitCode {
    let root = match env::current_dir() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("Could not find repository directory: {error}");
            return ExitCode::FAILURE;
        }
    };
    let script = root.join("scripts/probe-android-init-selinux.sh");
    if native_probe && !script.is_file() {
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

        let image_env = [
            "DROIDPC_IMAGES_DIR",
            "DROIDPC_IMAGE_MANIFEST",
            "DROIDPC_IMAGE_MANIFEST_SHA256",
        ];
        if native_probe
            && image_env[1..].iter().any(|key| {
                env::var_os(key).is_some_and(|value| !value.is_empty())
            })
        {
            eprintln!("Native probe requires the built-in verified image pair.");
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
        if cgroup_v2 {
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
