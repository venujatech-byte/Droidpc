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
        let mut command = if env::var("DROIDPC_CGROUP_V2").as_deref() == Ok("1")
        {
            let mut command = Command::new("systemd-run");
            command.args([
                "--user",
                "--scope",
                "--property=Delegate=cpu memory pids",
                "--",
                "/bin/sh",
                "-c",
                "membership=$(awk -F: '$1 == \"0\" { print $3; exit }' /proc/self/cgroup); case \"$membership\" in */run-*.scope) ;; *) echo \"Expected a private transient systemd scope; found: $membership\" >&2; exit 1 ;; esac; exec sudo env DROIDPC_PROBE_CGROUP_V2=1 DROIDPC_DELEGATED_CGROUP=\"$membership\" \"$@\"",
                "droidpc-cgroup-launch",
            ]);
            command
        } else {
            let mut command = Command::new("sudo");
            command.args(["env"]);
            command
        };
        let error = command
            .args(["DROIDPC_PROBE_HOST_CAPS=1", "DROIDPC_PROBE_WINDOW=1"])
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
            ))
            .arg(script)
            .exec();
        eprintln!("Could not launch Android: {error}");
    }
    #[cfg(not(unix))]
    eprintln!("Android container launch requires Linux");
    ExitCode::FAILURE
}
