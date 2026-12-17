use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::process::Command;

#[test]
fn launch_forwards_exact_image_paths_to_the_privileged_probe() {
    let temp = std::env::temp_dir().join(format!(
        "droidpc-launch-fixture-{}",
        std::process::id()
    ));
    fs::create_dir(&temp).unwrap();
    struct RemoveDir(std::path::PathBuf);
    impl Drop for RemoveDir {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }
    let _cleanup = RemoveDir(temp.clone());
    fs::create_dir_all(temp.join("target/release")).unwrap();
    fs::create_dir(temp.join("scripts")).unwrap();
    fs::write(temp.join("target/release/droidpc-window"), "").unwrap();
    fs::write(temp.join("scripts/probe-android-init-selinux.sh"), "").unwrap();
    let sudo = temp.join("sudo");
    fs::write(&sudo, "#!/bin/sh\nprintf '%s\\n' \"$@\"\n").unwrap();
    fs::set_permissions(&sudo, fs::Permissions::from_mode(0o700)).unwrap();
    let digest = "a".repeat(64);
    let inputs = [
        ("DROIDPC_IMAGES_DIR", "/home/fixture/new candidate"),
        ("DROIDPC_IMAGE_MANIFEST", "/home/fixture/my pair.json"),
        ("DROIDPC_IMAGE_MANIFEST_SHA256", digest.as_str()),
    ];
    for delegated in ["0", "1"] {
        let output = Command::new(env!("CARGO_BIN_EXE_droidpc-cli"))
            .current_dir(&temp)
            .args(["launch"])
            .env("PATH", &temp)
            .env("DROIDPC_CGROUP_V2", delegated)
            .envs(inputs)
            .output()
            .unwrap();
        assert!(output.status.success(), "{:?}", output.stderr);
        let args = String::from_utf8(output.stdout).unwrap();
        let argv: Vec<_> = args.lines().collect();
        let script = temp.join("scripts/probe-android-init-selinux.sh");
        assert_eq!(argv.last().copied(), script.to_str());
        for (key, value) in inputs {
            assert!(argv.contains(&format!("{key}={value}").as_str()));
            assert_eq!(
                argv.contains(&format!("--setenv={key}").as_str()),
                delegated == "1"
            );
        }
    }
}
