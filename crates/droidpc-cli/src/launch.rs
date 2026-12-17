use std::{env, path::Path, process::ExitCode};

pub fn run() -> ExitCode {
    let root = match env::current_dir() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("Could not find repository directory: {error}");
            return ExitCode::FAILURE;
        }
    };
    let script = root.join("scripts/probe-android-init-selinux.sh");
    if !script.is_file()
        || !Path::new("target/release/droidpc-window").is_file()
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
        let mut command = Command::new("sudo");
        command.args([
            "env",
            "DROIDPC_PROBE_HOST_CAPS=1",
            "DROIDPC_PROBE_WINDOW=1",
        ]);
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
                    .unwrap_or_else(|_| "1".into())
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
            command
                .arg(format!(
                    "--setenv=WAYLAND_DISPLAY={}",
                    env::var("WAYLAND_DISPLAY")
                        .unwrap_or_else(|_| "wayland-0".into())
                ))
                .arg("--")
                .arg(&script);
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
