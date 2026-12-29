//! Estimate only the visible, live assistant text. The app server's usage
//! notification is cumulative and arrives too late to time individual deltas.
use super::ChatWidget;
use std::collections::VecDeque;
use std::sync::Once;
use std::sync::OnceLock;
use std::time::Duration;
use std::time::Instant;

const TICK: Duration = Duration::from_millis(200);
const STALE: Duration = Duration::from_millis(1500);
const WINDOW: Duration = Duration::from_secs(3);
const MAX_BYTES: usize = 8192;

static TOKENIZER: OnceLock<tiktoken_rs::CoreBPE> = OnceLock::new();

#[derive(Default)]
pub(super) struct OutputSpeed {
    enabled: bool,
    stream: Option<Stream>,
    pub(super) label: Option<String>,
}

struct Stream {
    turn: String,
    item: String,
    samples: VecDeque<(Instant, String)>,
    bytes: usize,
    refresh: Instant,
}

impl OutputSpeed {
    pub(super) fn enable(&mut self, enabled: bool) {
        self.enabled = enabled;
        if !enabled {
            self.clear();
            return;
        }
        // Avoid loading the vocabulary on the input or drawing thread.
        static INIT: Once = Once::new();
        INIT.call_once(|| {
            let _ = std::thread::Builder::new()
                .name("codex-output-bpe".into())
                .spawn(|| {
                    if let Ok(bpe) = tiktoken_rs::o200k_base() {
                        let _ = TOKENIZER.set(bpe);
                    }
                });
        });
    }

    fn clear(&mut self) -> bool {
        self.stream = None;
        self.label.take().is_some()
    }

    fn push(&mut self, now: Instant, turn: &str, item: &str, delta: &str) {
        if !self.enabled || delta.is_empty() {
            return;
        }
        if delta.len() > MAX_BYTES {
            self.stream = None;
            return;
        }
        if self.stream.as_ref().is_some_and(|s| {
            s.item != item
                || s.turn != turn
                || s.samples
                    .back()
                    .is_some_and(|(t, _)| now.duration_since(*t) >= STALE)
        }) {
            self.stream = None;
        }
        let s = self.stream.get_or_insert_with(|| Stream {
            turn: turn.to_string(),
            item: item.to_string(),
            samples: VecDeque::new(),
            bytes: 0,
            refresh: now + TICK,
        });
        s.samples.push_back((now, delta.to_string()));
        s.bytes += delta.len();
        while s.bytes > MAX_BYTES
            || s.samples.len() > 512
            || s.samples
                .front()
                .is_some_and(|(t, _)| now.duration_since(*t) > WINDOW)
        {
            if let Some((_, text)) = s.samples.pop_front() {
                s.bytes -= text.len();
            }
        }
    }

    fn tick(&mut self, now: Instant, tokenizer: Option<&tiktoken_rs::CoreBPE>) -> bool {
        let Some(s) = self.stream.as_mut() else {
            return self.clear();
        };
        let Some((last, _)) = s.samples.back() else {
            return self.clear();
        };
        if now.duration_since(*last) >= STALE {
            return self.clear();
        }
        if s.samples.len() == 1 {
            s.refresh = now + TICK;
            return self.label.take().is_some();
        }
        if now < s.refresh {
            return false;
        }
        s.refresh = now + TICK;
        let Some(tokenizer) = tokenizer else {
            return false;
        };
        // The first arrival is a time origin. Excluding its bytes avoids
        // charging the first chunk to the first inter-arrival interval.
        let elapsed = last.duration_since(s.samples[0].0);
        if elapsed < TICK {
            return self.label.take().is_some();
        }
        let text: String = s
            .samples
            .iter()
            .skip(1)
            .map(|(_, text)| text.as_str())
            .collect();
        let tokens = tokenizer.encode_ordinary(&text).len();
        let rate = tokens as f64 / elapsed.as_secs_f64();
        let label = format!("≈{rate:.1} tok/s");
        self.label.replace(label.clone()).as_ref() != Some(&label)
    }
}

impl ChatWidget {
    pub(super) fn record_output_delta(&mut self, turn: &str, item: &str, delta: &str) {
        if self.output_speed.enabled
            && self.turn_lifecycle.agent_turn_running
            && self.turn_lifecycle.last_turn_id.as_deref() == Some(turn)
            && !self.statusline_disconnected
            && !self.terminal_title_requires_action()
        {
            let now = Instant::now();
            self.output_speed.push(now, turn, item, delta);
            self.tick_output_speed(now);
        }
    }

    pub(super) fn stop_output_speed(&mut self) {
        if self.output_speed.clear() {
            self.refresh_output_speed_label();
        }
    }

    pub(super) fn tick_output_speed(&mut self, now: Instant) {
        if !self.output_speed.enabled {
            return;
        }
        if !self.turn_lifecycle.agent_turn_running
            || self.statusline_disconnected
            || self.terminal_title_requires_action()
        {
            self.stop_output_speed();
            return;
        }
        if self.output_speed.tick(now, TOKENIZER.get()) {
            self.refresh_output_speed_label();
        }
        if let Some(s) = &self.output_speed.stream {
            self.frame_requester().schedule_frame_in(
                s.refresh
                    .saturating_duration_since(now)
                    .max(Duration::from_millis(16)),
            );
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use pretty_assertions::assert_eq;

    #[test]
    fn patched_output_speed_samples_visible_text_only() {
        let bpe = tiktoken_rs::o200k_base_singleton();
        let mut speed = OutputSpeed::default();
        let start = Instant::now();
        speed.push(start, "1", "1", "disabled");
        assert!(speed.stream.is_none());
        speed.enabled = true;
        let at = |ms| start + Duration::from_millis(ms);
        speed.push(start, "1", "1", "first chunk has no known duration");
        speed.push(start, "1", "1", "你");
        assert!(!speed.tick(start, Some(bpe)));
        assert_eq!(speed.label, None);
        speed.push(at(200), "1", "1", "好");
        speed.push(at(500), "1", "1", " 👩‍💻");
        assert!(speed.tick(at(500), Some(bpe)));
        let rate = bpe.encode_ordinary("你好 👩‍💻").len() as f64 * 2.0;
        assert_eq!(
            speed.label.as_deref(),
            Some(format!("≈{rate:.1} tok/s").as_str())
        );
        assert!(!speed.tick(at(501), Some(bpe)));
        speed.push(at(1000), "1", "1", " ok");
        assert!(speed.tick(at(1000), Some(bpe)));
        let rate = bpe.encode_ordinary("你好 👩‍💻 ok").len() as f64;
        assert_eq!(
            speed.label.as_deref(),
            Some(format!("≈{rate:.1} tok/s").as_str())
        );
        assert!(speed.tick(at(2500), Some(bpe)));
        assert_eq!(speed.label, None);
        assert!(speed.stream.is_none());
    }

    #[test]
    fn patched_output_speed_resets_on_request_and_turn_boundaries() {
        let bpe = tiktoken_rs::o200k_base_singleton();
        let mut speed = OutputSpeed {
            enabled: true,
            ..Default::default()
        };
        let mut now = Instant::now();
        for (turn, item) in [("1", "a"), ("1", "b"), ("2", "b")] {
            speed.push(now, turn, item, "start");
            speed.tick(now, Some(bpe));
            assert_eq!(speed.label, None);
            now += Duration::from_secs(1);
            speed.push(now, turn, item, " ok");
            assert!(speed.tick(now, Some(bpe)));
            assert_eq!(speed.label.as_deref(), Some("≈1.0 tok/s"));
        }
        now += STALE;
        speed.push(now, "2", "b", "after pause");
        assert!(speed.tick(now, Some(bpe)));
        for _ in 0..1000 {
            speed.push(now, "2", "b", "burst");
        }
        assert!(!speed.tick(now + TICK, Some(bpe)));
        assert_eq!(speed.label, None);
        speed.push(now + TICK, "2", "b", &"A".repeat(MAX_BYTES + 1));
        assert!(speed.stream.is_none());
        speed.enable(false);
        assert!(!speed.enabled);
    }
}
