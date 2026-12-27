//! Small, ordinary styled cells survive terminal scrolling, history clipping
//! and reflow. The two halves of a cell approximate square source pixels.
//! No source bytes or file names are emitted as terminal control sequences.

use super::local::ImageFile;
use crate::history_cell::HistoryCell;
use crate::history_cell::UserHistoryCell;
use crate::terminal_hyperlinks::HyperlinkLine;
use codex_terminal_detection::StdoutColorLevel;
use image::Rgba;
use ratatui::style::Color;
use ratatui::style::Style;
use ratatui::text::Line;
use ratatui::text::Span;
use std::io::IsTerminal;
use std::path::Path;
use std::path::PathBuf;

fn supported(tty: bool, level: StdoutColorLevel) -> bool {
    tty && level == StdoutColorLevel::TrueColor
}

pub(crate) fn append(lines: &mut Vec<HyperlinkLine>, cell: &dyn HistoryCell, width: u16) {
    if width < 4
        || !supported(
            std::io::stdout().is_terminal(),
            codex_terminal_detection::terminal_color_level(),
        )
        || crate::terminal_capabilities::interactive_terminal_warning().is_some()
    {
        return;
    }
    let mut paths: Vec<PathBuf> = Vec::new();
    if let Some(path) = cell.image_path() {
        paths.push(path.as_path().to_owned());
    }
    if let Some(user) = cell.as_any().downcast_ref::<UserHistoryCell>() {
        paths.extend(user.local_image_paths.iter().take(4).cloned());
    }
    // Use the Markdown renderer's resolved image markers, never arbitrary
    // links, URLs or substrings resembling a path. Wrapped labels share a source.
    for row in &*lines {
        if paths.len() >= 4 {
            break;
        }
        if let Some(copy) = row.source.as_ref().and_then(|s| s.copy.as_ref()) {
            for image in &copy.images {
                if paths.len() >= 4 {
                    break;
                }
                if !paths.iter().any(|path| path == image.path.as_ref()) {
                    paths.push(image.path.to_path_buf());
                }
            }
        }
    }
    for path in paths {
        if let Some(rows) = thumbnail(&path, width) {
            lines.extend(rows);
        }
    }
}

fn thumbnail(path: &Path, width: u16) -> Option<Vec<HyperlinkLine>> {
    let columns = width.checked_sub(2)?.min(48);
    if columns == 0 || !path.is_absolute() {
        return None;
    }
    let preview = ImageFile::at(path)?.read()?;
    let pixels = preview.thumbnail(u32::from(columns), 24).to_rgba8();
    let color = |pixel: &Rgba<u8>| match pixel.0 {
        [_, _, _, 0] => Color::Reset,
        [r, g, b, _] => Color::Rgb(r, g, b),
    };
    let mut rows = Vec::new();
    for y in (0..pixels.height()).step_by(2) {
        let mut spans = vec![Span::raw("  ")];
        for x in 0..pixels.width() {
            let top = color(pixels.get_pixel(x, y));
            let bottom = pixels
                .get_pixel_checked(x, y + 1)
                .map_or(Color::Reset, color);
            let (glyph, style) = match (top, bottom) {
                (Color::Reset, Color::Reset) => (" ", Style::default()),
                (Color::Reset, bottom) => ("▄", Style::default().fg(bottom)),
                (top, bottom) => ("▀", Style::default().fg(top).bg(bottom)),
            };
            spans.push(Span::styled(glyph, style));
        }
        rows.push(HyperlinkLine::new(Line::from(spans)));
    }
    Some(rows)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn patched_scrollback_requires_color_terminal_and_bounded_local_image() {
        assert!(supported(true, StdoutColorLevel::TrueColor));
        assert!(!supported(false, StdoutColorLevel::TrueColor));
        assert!(!supported(true, StdoutColorLevel::Unknown));
        assert!(!supported(true, StdoutColorLevel::Ansi16));
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("preview.png");
        assert!(thumbnail(&path, 80).is_none());
        std::fs::write(&path, b"invalid image").unwrap();
        assert!(thumbnail(&path, 80).is_none());
        image::RgbaImage::from_fn(40, 20, |_, y| {
            if y % 2 == 0 {
                Rgba([220, 30, 10, 255])
            } else {
                Rgba([0, 80, 125, 255])
            }
        })
        .save(&path)
        .unwrap();
        let rows = thumbnail(&path, 80).unwrap();
        assert_eq!(rows.len(), 10);
        assert_eq!(
            rows[0].line.spans[1].style.fg,
            Some(Color::Rgb(220, 30, 10))
        );
        assert_eq!(rows[0].line.spans[1].style.bg, Some(Color::Rgb(0, 80, 125)));
        assert!(thumbnail(&path, 2).is_none());
        assert!(
            thumbnail(&path, 14)
                .unwrap()
                .iter()
                .all(|row| row.line.width() <= 14)
        );
    }
}
