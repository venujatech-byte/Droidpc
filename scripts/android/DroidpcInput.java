import android.os.SystemClock;
import android.view.InputDevice;
import android.view.InputEvent;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.MotionEvent;
import java.io.BufferedInputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

/** Persistent guest-side input bridge for the single-display fallback viewer. */
public final class DroidpcInput {
    // Includes the LF terminator. Match droidpc-window's Linux FIFO limit.
    static final int MAX_FRAME_BYTES = 4096;
    private static final String TEXT_PREFIX = "text-raw ";
    private static final int WAIT_FOR_FINISH = 2;
    private static Object manager;
    private static Method inject;

    static float number(String value, float min, float max) {
        float parsed = Float.parseFloat(value);
        if (!Float.isFinite(parsed) || parsed < min || parsed > max)
            throw new IllegalArgumentException("input value outside bounds");
        return parsed;
    }

    static String readFrame(InputStream reader, byte[] body) throws IOException {
        int count = 0;
        boolean valid = true;
        for (int next; (next = reader.read()) != -1;) {
            if (next == '\n') {
                if (!valid || count == 0) throw new IllegalArgumentException("invalid input frame");
                return new String(body, 0, count, StandardCharsets.US_ASCII);
            }
            // Drain a rejected frame through LF without storing its remainder.
            if (next < 0x20 || next > 0x7e || count == body.length) valid = false;
            if (valid) body[count++] = (byte) next;
        }
        if (count != 0 || !valid) throw new IllegalArgumentException("unterminated input frame");
        return null;
    }

    static String[] command(String line) {
        if (line.isEmpty() || line.length() >= MAX_FRAME_BYTES
                || !line.chars().allMatch(ch -> ch >= 0x20 && ch <= 0x7e))
            throw new IllegalArgumentException("invalid input line");
        if (line.startsWith(TEXT_PREFIX)) {
            String text = line.substring(TEXT_PREFIX.length());
            if (text.isEmpty()) throw new IllegalArgumentException("missing text payload");
            return new String[]{"text-raw", text};
        }
        String[] args = line.trim().split(" +");
        switch (args[0]) {
            case "scroll":
                if (args.length != 5) throw new IllegalArgumentException();
                number(args[1], 0, 8191); number(args[2], 0, 8191);
                number(args[3], -4, 4); number(args[4], -4, 4);
                break;
            case "tap":
                if (args.length != 3) throw new IllegalArgumentException();
                number(args[1], 0, 8191); number(args[2], 0, 8191);
                break;
            case "swipe":
                if (args.length != 6) throw new IllegalArgumentException();
                for (int i = 1; i < 5; i++) number(args[i], 0, 8191);
                number(args[5], 1, 1000);
                break;
            case "key":
                if (args.length != 2 || !args[1].matches("[0-9]{1,3}"))
                    throw new IllegalArgumentException();
                break;
            case "text": // Retain the old viewer's Android input shell encoding.
                if (args.length != 2 || !args[1].matches("[\\x21-\\x7e]+"))
                    throw new IllegalArgumentException();
                break;
            default: throw new IllegalArgumentException("unknown input command");
        }
        return args;
    }

    private static void connectInputManager() throws Exception {
        if (manager == null) {
            Class<?> type = Class.forName("android.hardware.input.InputManager");
            inject = type.getMethod("injectInputEvent", InputEvent.class, int.class);
            manager = type.getMethod("getInstance").invoke(null);
        }
    }

    private static void text(String text) throws Exception {
        // Use Android's own virtual keyboard mapping, without the shell's
        // %s -> space transform, so leading/trailing spaces and %s stay literal.
        KeyEvent[] events = KeyCharacterMap.load(KeyCharacterMap.VIRTUAL_KEYBOARD)
                .getEvents(text.toCharArray());
        if (events == null) throw new IllegalArgumentException("cannot map text to guest keys");
        connectInputManager();
        boolean accepted = true;
        for (KeyEvent event : events) {
            event.setSource(InputDevice.SOURCE_KEYBOARD);
            accepted &= Boolean.TRUE.equals(inject.invoke(manager, event, WAIT_FOR_FINISH));
        }
        if (!accepted) throw new IllegalStateException("Android rejected a text key event");
    }

    private static void scroll(String[] args) throws Exception {
        connectInputManager();
        MotionEvent.PointerProperties properties = new MotionEvent.PointerProperties();
        properties.id = 0;
        properties.toolType = MotionEvent.TOOL_TYPE_MOUSE;
        MotionEvent.PointerCoords coords = new MotionEvent.PointerCoords();
        coords.x = Float.parseFloat(args[1]);
        coords.y = Float.parseFloat(args[2]);
        coords.setAxisValue(MotionEvent.AXIS_HSCROLL, Float.parseFloat(args[3]));
        coords.setAxisValue(MotionEvent.AXIS_VSCROLL, Float.parseFloat(args[4]));
        long now = SystemClock.uptimeMillis();
        MotionEvent event = MotionEvent.obtain(now, now, MotionEvent.ACTION_SCROLL,
                1, new MotionEvent.PointerProperties[]{properties},
                new MotionEvent.PointerCoords[]{coords}, 0, 0, 1, 1, -1, 0,
                InputDevice.SOURCE_MOUSE, 0);
        try {
            MotionEvent hover = MotionEvent.obtain(event);
            hover.setAction(MotionEvent.ACTION_HOVER_MOVE);
            try { inject.invoke(manager, hover, 0); }
            finally { hover.recycle(); }
            if (!Boolean.TRUE.equals(inject.invoke(manager, event, 0)))
                throw new IllegalStateException("Android rejected scroll event");
        } finally { event.recycle(); }
    }

    public static void main(String[] ignored) throws Exception {
        BufferedInputStream reader = new BufferedInputStream(System.in);
        byte[] body = new byte[MAX_FRAME_BYTES - 1];
        for (;;) {
            String line;
            try {
                line = readFrame(reader, body);
            } catch (IllegalArgumentException error) {
                System.err.println("Android input: " + error);
                continue;
            }
            if (line == null) break;
            try {
                String[] args = command(line);
                if (args[0].equals("scroll")) {
                    scroll(args);
                } else if (args[0].equals("text-raw")) {
                    text(args[1]);
                } else {
                    String[] argv = new String[args.length + 1];
                    argv[0] = "/system/bin/input";
                    System.arraycopy(args, 0, argv, 1, args.length);
                    if (argv[1].equals("key")) argv[1] = "keyevent";
                    Process process = new ProcessBuilder(Arrays.asList(argv)).inheritIO()
                            .redirectInput(new File("/dev/null")).start();
                    if (process.waitFor() != 0) System.err.println("Android input command failed");
                }
            } catch (Exception error) {
                System.err.println("Android input: " + error);
            }
        }
    }
}
