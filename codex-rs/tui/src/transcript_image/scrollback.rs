//! Small, ordinary styled cells survive terminal scrolling, history clipping
//! and reflow. The two halves of a cell approximate square source pixels.
//! No source bytes or file names are emitted as terminal control sequences.

use super::PreparedImage;
use super::PreviewKind;
use super::local::ImageFile;
use crate::history_cell::HistoryCell;
use crate::history_cell::UserHistoryCell;
use crate::pets::ImageProtocol;
use crate::pets::KittyPlacement;
use crate::terminal_hyperlinks::HyperlinkLine;
use crate::terminal_hyperlinks::LogicalLineSource;
use codex_terminal_detection::StdoutColorLevel;
use crossterm::cursor::MoveToColumn;
use crossterm::cursor::RestorePosition;
use crossterm::cursor::SavePosition;
use crossterm::queue;
use image::Rgba;
use ratatui::style::Color;
use ratatui::style::Style;
use ratatui::text::Line;
use ratatui::text::Span;
use std::io::IsTerminal;
use std::io::Write;
use std::path::Path;
use std::path::PathBuf;
use std::sync::Arc;

/// Scrollback is written one row at a time at the bottom of the scroll
/// region. A multi-row placement there would overwrite the composer. Slicing
/// also lets a row-capped replay retain the bottom portion of a thumbnail.
#[derive(Debug, Eq, PartialEq)]
pub(crate) struct Strip {
    columns: u16,
    payload: Vec<u8>,
}

impl Strip {
    pub(crate) fn write(&self, writer: &mut impl Write, width: usize) -> std::io::Result<()> {
        if usize::from(self.columns) + 2 > width {
            return Ok(());
        }
        queue!(writer, SavePosition, MoveToColumn(2))?;
        writer.write_all(&self.payload)?;
        queue!(writer, RestorePosition)
    }
}

fn raster(
    file: &ImageFile,
    width: u16,
    protocol: ImageProtocol,
    cells: Option<(u32, u32)>,
) -> Option<Vec<HyperlinkLine>> {
    let image = PreparedImage::load_for_cells(
        file,
        width.checked_sub(2)?,
        protocol,
        PreviewKind::Inspected,
        cells,
    )?
    .image;
    let mut lines = Vec::new();
    for y in 0..u32::from(image.rows) {
        let top = y * image.cell_height;
        let height = image.cell_height.min(image.pixels.height() - top);
        let strip = image::imageops::crop_imm(&image.pixels, 0, top, image.pixels.width(), height)
            .to_image();
        // Foot may discard Sixel placements once their cells scroll offscreen.
        // Paint a matching text thumbnail first so history retains the image.
        let line = if protocol == ImageProtocol::Sixel {
            let pixels = image::imageops::thumbnail(&strip, u32::from(image.columns), 2);
            pixel_row(&pixels, 0)
        } else {
            Line::default()
        };
        let payload = match protocol {
            ImageProtocol::Sixel => {
                crate::pets::encode_rgba(strip.as_raw(), strip.width(), strip.height()).ok()?
            }
            ImageProtocol::Kitty => {
                let mut png = std::io::Cursor::new(Vec::new());
                image::DynamicImage::ImageRgba8(strip)
                    .write_to(&mut png, image::ImageFormat::Png)
                    .ok()?;
                crate::pets::kitty_transmit_png_bytes(
                    png.get_ref(),
                    image.columns,
                    1,
                    KittyPlacement::Scrollback,
                )
                .ok()?
                .into_bytes()
            }
            ImageProtocol::KittyLocalFile => return None,
        };
        let mut source = LogicalLineSource::new(String::new());
        source.raster = Some(Arc::new(Strip {
            columns: image.columns,
            payload,
        }));
        let mut row = HyperlinkLine::new(line);
        row.source = Some(source);
        lines.push(row);
    }
    Some(lines)
}

fn supported(tty: bool, level: StdoutColorLevel) -> bool {
    tty && level == StdoutColorLevel::TrueColor
}

pub(crate) fn append(lines: &mut Vec<HyperlinkLine>, cell: &dyn HistoryCell, width: u16) {
    if width < 4
        || !std::io::stdout().is_terminal()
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
    if paths.is_empty() {
        return;
    }
    let protocol = crate::terminal_capabilities::images::detect_pet_image_support().protocol();
    let cells = crate::tui::image_cells::terminal_cell_size();
    for path in paths {
        if !path.is_absolute() {
            continue;
        }
        if let Some(protocol @ (ImageProtocol::Kitty | ImageProtocol::Sixel)) = protocol
            && let Some(file) = ImageFile::at(&path)
            && let Some(rows) = raster(&file, width, protocol, cells)
        {
            lines.extend(rows);
        } else if supported(
            std::io::stdout().is_terminal(),
            codex_terminal_detection::terminal_color_level(),
        ) && let Some(rows) = thumbnail(&path, width)
        {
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
    Some(
        (0..pixels.height())
            .step_by(2)
            .map(|y| HyperlinkLine::new(pixel_row(&pixels, y)))
            .collect(),
    )
}

fn pixel_row(pixels: &image::RgbaImage, y: u32) -> Line<'static> {
    let color = |pixel: &Rgba<u8>| match pixel.0 {
        [_, _, _, 0] => Color::Reset,
        [r, g, b, _] => Color::Rgb(r, g, b),
    };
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
    Line::from(spans)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn patched_scrollback_emits_one_cursor_neutral_strip_per_row() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("image.png");
        image::RgbaImage::from_pixel(48, 32, Rgba([240, 70, 40, 255]))
            .save(&path)
            .unwrap();
        let file = ImageFile::at(&path).unwrap();
        assert!(raster(&file, 80, ImageProtocol::Sixel, None).is_none());
        for (protocol, header) in [
            (ImageProtocol::Kitty, "\x1b_Ga=T"),
            (ImageProtocol::Sixel, "\x1bP9;1;0q"),
        ] {
            let rows = raster(&file, 80, protocol, Some((8, 16))).unwrap();
            assert_eq!(rows.len(), 2);
            for row in rows {
                if protocol == ImageProtocol::Sixel {
                    assert_eq!(row.line.width(), 8);
                    assert_eq!(row.line.spans[1].style.bg, Some(Color::Rgb(240, 70, 40)));
                }
                let strip = row.source.unwrap().raster.unwrap();
                let mut output = Vec::new();
                strip.write(&mut output, 4).unwrap();
                assert!(output.is_empty());
                strip.write(&mut output, 80).unwrap();
                let output = String::from_utf8(output).unwrap();
                assert!(output.contains(header));
                assert!(!output.contains("image.png"));
                assert!(!output.contains('\n'));
                if protocol == ImageProtocol::Kitty {
                    assert!(output.contains("r=1"));
                    assert!(!output.contains(",i="));
                }
            }
        }
    }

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
