"""Cross-check the fallback FIFO protocol without a guest or Android SDK."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / "scripts/android/DroidpcInput.java"
FRAME = ROOT / "crates/droidpc-window/src/input.rs"

# Only the Android calls reached by the bridge are stubbed. In particular,
# recording the text handed to KeyCharacterMap does not test guest key mapping.
STUBS = {
    "os/SystemClock": """
        public class SystemClock { public static long uptimeMillis() { return 0; } }
    """,
    "view/InputDevice": """
        public class InputDevice {
            public static final int SOURCE_MOUSE = 1, SOURCE_KEYBOARD = 2;
        }
    """,
    "view/InputEvent": "public class InputEvent {}",
    "view/KeyEvent": """
        public class KeyEvent extends InputEvent {
            public void setSource(int source) {
                if (source != InputDevice.SOURCE_KEYBOARD) throw new AssertionError(source);
            }
        }
    """,
    "view/KeyCharacterMap": """
        public class KeyCharacterMap {
            public static final int VIRTUAL_KEYBOARD = -1;
            public static KeyCharacterMap load(int device) { return new KeyCharacterMap(); }
            public KeyEvent[] getEvents(char[] text) {
                System.out.print(new String(text));
                return new KeyEvent[]{new KeyEvent()};
            }
        }
    """,
    "view/MotionEvent": """
        public class MotionEvent extends InputEvent {
            public static final int TOOL_TYPE_MOUSE = 1, AXIS_HSCROLL = 2,
                AXIS_VSCROLL = 3, ACTION_SCROLL = 4, ACTION_HOVER_MOVE = 5;
            public static class PointerProperties { public int id, toolType; }
            public static class PointerCoords {
                public float x, y;
                public void setAxisValue(int axis, float value) {}
            }
            public static MotionEvent obtain(long down, long now, int action, int count,
                    PointerProperties[] props, PointerCoords[] coords, int meta, int buttons,
                    float x, float y, int device, int edge, int source, int flags) {
                return new MotionEvent();
            }
            public static MotionEvent obtain(MotionEvent motion) { return new MotionEvent(); }
            public void setAction(int action) {}
            public void recycle() {}
        }
    """,
    "hardware/input/InputManager": """
        import android.view.InputEvent;
        import android.view.KeyEvent;
        public class InputManager {
            public static InputManager getInstance() { return new InputManager(); }
            public boolean injectInputEvent(InputEvent event, int mode) {
                return mode == (event instanceof KeyEvent ? 2 : 0);
            }
        }
    """,
}

CHECK = r'''
import java.io.BufferedInputStream;
import java.util.Arrays;

public class InputCheck {
    private static String repeat(String value, int count) {
        return String.join("", java.util.Collections.nCopies(count, value));
    }

    public static void main(String[] selection) throws Exception {
        if (selection.length > 0) {
            String[][] expected = {
                {"tap", "12", "34"}, {"scroll", "12", "34", ".016", "-.031"},
                {"swipe", "1", "2", "30", "40", "250"}, {"key", "4"},
                {"text-raw", "  literal %s and spaces  "},
                {"text-raw", repeat("x", 1100)},
                {"text-raw", repeat(" ", 4086)}
            };
            BufferedInputStream input = new BufferedInputStream(System.in);
            byte[] frame = new byte[DroidpcInput.MAX_FRAME_BYTES - 1];
            for (String[] args : expected) {
                String line = DroidpcInput.readFrame(input, frame);
                if (line == null || !Arrays.equals(args, DroidpcInput.command(line)))
                    throw new AssertionError("FIFO frame did not preserve " + args[0]);
            }
            if (DroidpcInput.readFrame(input, frame) != null)
                throw new AssertionError("unexpected frame after valid stream");
            return;
        }
        for (String line : new String[]{"scroll 12 34 .016 -.031", "tap 12 34",
                "swipe 1 2 30 40 250", "key 4", "text hello%sworld"})
            DroidpcInput.command(line);
        for (String line : new String[]{"scroll 0 0 NaN 1", "scroll 0 0 Infinity 1",
                "scroll 0 0 5 1", "scroll 0 0 .2", "tap -1 0", "key 4;id",
                "text hello world", "oops 1", "text-raw ", "text-raw bad\tdata"}) {
            try { DroidpcInput.command(line); throw new AssertionError(line); }
            catch (IllegalArgumentException expected) { }
        }
    }
}
'''

RUST = r'''
#[path = "input.rs"]
mod input;
use input::InputFrame;

fn main() {
    let mut pipe = std::io::stdout().lock();
    for command in ["tap 12 34", "scroll 12 34 .016 -.031", "swipe 1 2 30 40 250", "key 4"] {
        InputFrame::command(command.into()).unwrap().write_to(&mut pipe).unwrap();
    }
    for text in ["  literal %s and spaces  ".into(), "x".repeat(1100), " ".repeat(4086)] {
        InputFrame::text(&text).unwrap().write_to(&mut pipe).unwrap();
    }
}
'''


class InputBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.java = shutil.which("java")
        javac = shutil.which("javac")
        if not cls.java:
            raise unittest.SkipTest("Java is not installed")
        if javac:
            compiler, release = [javac], ["--release", "8"]
        else:
            # A modular JRE can contain javac but not the full JDK's ct.sym.
            compiler = [cls.java, "-m", "jdk.compiler/com.sun.tools.javac.Main"]
            release = ["-source", "8", "-target", "8"]
        if subprocess.run([*compiler, "-version"], capture_output=True, timeout=10).returncode != 0:
            raise unittest.SkipTest("Java compiler is not installed")

        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name)
        sources = [BRIDGE]
        for name, source in STUBS.items():
            package = name.rsplit("/", 1)[0].replace("/", ".")
            path = cls.work / f"android/{name}.java"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"package android.{package};\n{source}", encoding="utf-8")
            sources.append(path)
        check = cls.work / "InputCheck.java"
        check.write_text(CHECK, encoding="utf-8")
        subprocess.run(
            [*compiler, *release, "-Xlint:-options", "-d", cls.work, *sources, check],
            check=True, timeout=30,
        )

    def run_java(self, entry, *args, wire=b""):
        return subprocess.run(
            [self.java, "-cp", self.work, entry, *args],
            input=wire, capture_output=True, check=True, timeout=30,
        )

    def test_command_validation_keeps_legacy_input(self):
        self.run_java("InputCheck")

    def test_rust_frames_cross_the_guest_decoder_without_loss(self):
        rustc = os.environ.get("RUSTC") or shutil.which("rustc")
        if not rustc:
            self.skipTest("rustc is not installed")
        shutil.copyfile(FRAME, self.work / "input.rs")
        fixture = self.work / "wire_fixture.rs"
        fixture.write_text(RUST, encoding="utf-8")
        binary = self.work / "wire_fixture"
        subprocess.run([rustc, "--edition", "2024", fixture, "-o", binary], check=True, timeout=30)
        if not hasattr(os, "mkfifo"):
            wire = subprocess.check_output([binary], timeout=10)
            self.assertEqual(self.run_java("InputCheck", "cross", wire=wire).stderr, b"")
            return

        fifo = self.work / "guest-input.fifo"
        os.mkfifo(fifo, mode=0o600)
        # The Linux read/write guard lets both endpoints open without blocking.
        # Drop it and the Rust writer so the guest receives real FIFO EOF.
        with os.fdopen(os.open(fifo, os.O_RDWR), "rb", buffering=0) as guard:
            with fifo.open("rb", buffering=0) as source, fifo.open("wb", buffering=0) as writer:
                self.assertGreaterEqual(os.fpathconf(writer, "PC_PIPE_BUF"), 4096)
                with subprocess.Popen(
                    [self.java, "-cp", self.work, "InputCheck", "cross"],
                    stdin=source, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                ) as guest:
                    guard.close()
                    try:
                        subprocess.run([binary], stdout=writer, check=True, timeout=10)
                        writer.close()
                        output, errors = guest.communicate(timeout=30)
                    finally:
                        if guest.poll() is None:
                            guest.kill()
                    self.assertEqual(guest.returncode, 0, errors)
                    self.assertEqual((output, errors), (b"", b""))

    def test_bridge_drops_bad_frames_and_routes_literal_text(self):
        wire = (b"text-raw \x80garbled\n"
                + b"text-raw " + b"x" * 8000 + b"\n"
                + b"scroll 12 34 .016 -.031\ntext-raw  literal %s \n"
                + b"text-raw unfinished")
        result = self.run_java("DroidpcInput", wire=wire)
        self.assertEqual(result.stdout, b" literal %s ")
        self.assertEqual(result.stderr.count(b"invalid input frame"), 2)
        self.assertEqual(result.stderr.count(b"unterminated input frame"), 1)
        self.assertEqual(len(result.stderr.splitlines()), 3)
