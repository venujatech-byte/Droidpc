use std::io::{self, Write};

// Including the one-byte LF terminator. Linux guarantees atomic writes of
// at most PIPE_BUF (4096 bytes) to the guest input FIFO. Keep Java in sync.
const MAX_FRAME_BYTES: usize = 4096;
const TEXT_PREFIX: &str = "text-raw ";

pub(crate) struct InputFrame(String);

impl InputFrame {
    pub(crate) fn command(mut command: String) -> Result<Self, &'static str> {
        if command.is_empty() || command.len() >= MAX_FRAME_BYTES {
            return Err("command is empty or exceeds the input frame limit");
        }
        if !command.bytes().all(|byte| (b' '..=b'~').contains(&byte)) {
            return Err("only printable ASCII is supported by the fallback");
        }
        command.push('\n');
        Ok(Self(command))
    }

    pub(crate) fn text(text: &str) -> Result<Self, &'static str> {
        if text.is_empty() || text.len() >= MAX_FRAME_BYTES - TEXT_PREFIX.len()
        {
            return Err("text is empty or exceeds the input frame limit");
        }
        Self::command(format!("{TEXT_PREFIX}{text}"))
    }

    pub(crate) fn write_to(&self, writer: &mut impl Write) -> io::Result<()> {
        loop {
            match writer.write(self.0.as_bytes()) {
                Ok(n) if n == self.0.len() => return Ok(()),
                Ok(_) => {
                    // Never attempt a second, potentially interleaved write.
                    return Err(io::Error::new(
                        io::ErrorKind::WriteZero,
                        "short Android input FIFO write",
                    ));
                }
                Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
                Err(error) => return Err(error),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_preserves_spaces_literal_percent_and_maximum_length() {
        let mut bytes = Vec::new();
        InputFrame::text("  Hello %s world!  ")
            .unwrap()
            .write_to(&mut bytes)
            .unwrap();
        assert_eq!(bytes, b"text-raw   Hello %s world!  \n");

        let limit = MAX_FRAME_BYTES - TEXT_PREFIX.len() - 1;
        assert!(InputFrame::text(&" ".repeat(limit)).is_ok());
        assert!(InputFrame::text(&" ".repeat(limit + 1)).is_err());
        for rejected in ["", "λ", "first\nsecond", "tab\tstop"] {
            assert!(InputFrame::text(rejected).is_err());
        }
    }

    struct Pipe {
        calls: usize,
        result: fn(usize, usize) -> io::Result<usize>,
    }

    impl Write for Pipe {
        fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
            self.calls += 1;
            (self.result)(self.calls, bytes.len())
        }

        fn flush(&mut self) -> io::Result<()> {
            Ok(())
        }
    }

    #[test]
    fn full_pipe_does_not_retry_and_short_write_does_not_split_frame() {
        let frame = InputFrame::command("key 4".into()).unwrap();
        let mut full = Pipe {
            calls: 0,
            result: |_, _| Err(io::ErrorKind::WouldBlock.into()),
        };
        assert_eq!(
            frame.write_to(&mut full).unwrap_err().kind(),
            io::ErrorKind::WouldBlock,
        );
        assert_eq!(full.calls, 1);

        let mut short = Pipe {
            calls: 0,
            result: |_, n| Ok(n - 1),
        };
        assert_eq!(
            frame.write_to(&mut short).unwrap_err().kind(),
            io::ErrorKind::WriteZero,
        );
        assert_eq!(short.calls, 1);
    }

    #[test]
    fn retries_only_an_interrupted_write() {
        let frame = InputFrame::command("key 4".into()).unwrap();
        let mut interrupted = Pipe {
            calls: 0,
            result: |calls, n| match calls {
                1 => Err(io::ErrorKind::Interrupted.into()),
                _ => Ok(n),
            },
        };
        frame.write_to(&mut interrupted).unwrap();
        assert_eq!(interrupted.calls, 2);
    }
}
