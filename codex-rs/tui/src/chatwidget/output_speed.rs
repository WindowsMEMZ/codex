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
    running: bool,
    live_item: Option<String>,
    stream: Option<Stream>,
    pub(super) label: Option<String>,
}

struct Stream {
    samples: VecDeque<(Instant, String)>,
    bytes: usize,
    refresh: Instant,
}

impl OutputSpeed {
    pub(super) fn enable(&mut self, enabled: bool) {
        self.enabled = enabled;
        if !enabled {
            self.stream = None;
            self.label = None;
            return;
        }
        if self.running && self.label.is_none() {
            self.label = Some("— tok/s".into());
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

    fn reset(&mut self, running: bool) -> bool {
        self.running = running;
        self.live_item = None;
        self.stream = None;
        let label = (running && self.enabled).then(|| "— tok/s".to_owned());
        std::mem::replace(&mut self.label, label.clone()) != label
    }

    // Preserve the reading, never the time origin, across sampling boundaries.
    fn pause(&mut self) -> bool {
        self.stream = None;
        self.retain_label()
    }

    fn retain_label(&mut self) -> bool {
        if let Some(label) = &mut self.label
            && label.starts_with('≈')
        {
            label.insert_str(0, "last ");
            return true;
        }
        false
    }

    fn push(&mut self, now: Instant, item: &str, delta: &str) {
        if !self.enabled
            || !self.running
            || self.live_item.as_deref() != Some(item)
            || delta.is_empty()
        {
            return;
        }
        if let Some((last, _)) = self.stream.as_ref().and_then(|s| s.samples.back()) {
            if now < *last {
                return;
            }
            if now.duration_since(*last) >= STALE {
                self.stream = None;
            }
        }
        if delta.len() > MAX_BYTES {
            self.stream = None;
            return;
        }
        let s = self.stream.get_or_insert_with(|| Stream {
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
            return self.pause();
        };
        let Some((last, _)) = s.samples.back() else {
            return self.pause();
        };
        if now.duration_since(*last) >= STALE {
            return self.pause();
        }
        if s.samples.len() == 1 && now < s.refresh {
            return self.retain_label();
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
            return self.retain_label();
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
            self.output_speed.push(now, item, delta);
            self.tick_output_speed(now);
        }
    }

    pub(super) fn reset_output_speed(&mut self) {
        if self
            .output_speed
            .reset(self.turn_lifecycle.agent_turn_running)
        {
            self.refresh_output_speed_label();
        }
    }

    pub(super) fn stop_output_speed(&mut self) {
        if self.output_speed.reset(false) {
            self.refresh_output_speed_label();
        }
    }

    pub(super) fn pause_output_speed(&mut self) {
        if self.output_speed.pause() {
            self.refresh_output_speed_label();
        }
    }

    pub(super) fn set_output_item(&mut self, turn: &str, item: Option<&str>) {
        if self.turn_lifecycle.last_turn_id.as_deref() != Some(turn) || !self.output_speed.running {
            return;
        }
        self.output_speed.live_item = item.map(str::to_owned);
        self.pause_output_speed();
    }

    pub(super) fn close_output_item(&mut self, turn: &str, item: &str) {
        if self.output_speed.live_item.as_deref() == Some(item) {
            self.set_output_item(turn, None);
        }
    }

    pub(super) fn tick_output_speed(&mut self, now: Instant) {
        if !self.output_speed.enabled || !self.output_speed.running {
            return;
        }
        if !self.turn_lifecycle.agent_turn_running {
            self.stop_output_speed();
            return;
        }
        if self.statusline_disconnected || self.terminal_title_requires_action() {
            self.pause_output_speed();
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
        speed.push(start, "1", "disabled");
        assert!(speed.stream.is_none());
        speed.enabled = true;
        speed.reset(true);
        speed.live_item = Some("1".into());
        let at = |ms| start + Duration::from_millis(ms);
        speed.push(start, "1", "first chunk has no known duration");
        speed.push(start, "1", "你");
        assert!(!speed.tick(start, Some(bpe)));
        assert_eq!(speed.label.as_deref(), Some("— tok/s"));
        speed.push(at(200), "1", "好");
        speed.push(at(500), "1", " 👩‍💻");
        assert!(speed.tick(at(500), Some(bpe)));
        let rate = bpe.encode_ordinary("你好 👩‍💻").len() as f64 * 2.0;
        assert_eq!(
            speed.label.as_deref(),
            Some(format!("≈{rate:.1} tok/s").as_str())
        );
        assert!(!speed.tick(at(501), Some(bpe)));
        speed.push(at(1000), "1", " ok");
        assert!(speed.tick(at(1000), Some(bpe)));
        let rate = bpe.encode_ordinary("你好 👩‍💻 ok").len() as f64;
        assert_eq!(
            speed.label.as_deref(),
            Some(format!("≈{rate:.1} tok/s").as_str())
        );
        assert!(speed.tick(at(2500), Some(bpe)));
        assert_eq!(speed.label, Some(format!("last ≈{rate:.1} tok/s")));
        assert!(speed.stream.is_none());
    }

    #[test]
    fn patched_output_speed_excludes_waits_and_ignores_late_or_empty_deltas() {
        let bpe = tiktoken_rs::o200k_base_singleton();
        let mut speed = OutputSpeed {
            enabled: true,
            ..Default::default()
        };
        let start = Instant::now();
        let at = |ms| start + Duration::from_millis(ms);
        speed.reset(true);
        speed.live_item = Some("a".into());
        speed.push(start, "a", "first");
        speed.push(at(500), "a", " ok");
        assert!(speed.tick(at(500), Some(bpe)));
        assert_eq!(speed.label.as_deref(), Some("≈2.0 tok/s"));
        assert!(speed.pause());
        assert!(!speed.pause());
        assert!(!speed.tick(at(60000), Some(bpe)));
        assert_eq!(speed.label.as_deref(), Some("last ≈2.0 tok/s"));
        speed.live_item = Some("b".into());
        speed.push(at(60000), "a", "late");
        speed.push(at(60500), "b", "");
        assert!(speed.stream.is_none());
        speed.push(at(61000), "b", "resume");
        speed.push(at(60999), "b", "out of order");
        assert!(!speed.tick(at(61000), Some(bpe)));
        speed.push(at(62000), "b", " ok");
        assert!(speed.tick(at(62000), Some(bpe)));
        assert_eq!(speed.label.as_deref(), Some("≈1.0 tok/s"));
        for _ in 0..1000 {
            speed.push(at(66000), "b", "burst");
        }
        assert!(speed.tick(at(66200), Some(bpe)));
        assert_eq!(speed.label.as_deref(), Some("last ≈1.0 tok/s"));
        speed.push(at(67000), "b", &"A".repeat(MAX_BYTES + 1));
        assert!(speed.stream.is_none());
        speed.reset(false);
        speed.push(at(68000), "b", "after cancel");
        assert_eq!(speed.label, None);
        speed.reset(true);
        assert_eq!(speed.label.as_deref(), Some("— tok/s"));
        speed.enable(false);
        assert_eq!(speed.label, None);
    }
}
