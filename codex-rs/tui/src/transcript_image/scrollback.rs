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
use base64::Engine as _;
use base64::engine::general_purpose::STANDARD;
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

fn raster_row(line: Line<'static>, columns: u16, payload: Vec<u8>) -> HyperlinkLine {
    let mut source = LogicalLineSource::new(String::new());
    source.raster = Some(Arc::new(Strip { columns, payload }));
    let mut row = HyperlinkLine::new(line);
    row.source = Some(source);
    row
}

/// https://iterm2.com/documentation-images.html
/// Bound the grid independently of terminal pixel reports. Keep a spare
/// column for the cursor after the image, and pad the last strip rather
/// than stretching a partial row. Never transmit a path or original bytes.
fn iterm_rows(
    file: &ImageFile,
    width: u16,
    cells: Option<(u32, u32)>,
) -> Option<Vec<HyperlinkLine>> {
    let columns = width.checked_sub(3)?.min(48);
    if columns == 0 {
        return None;
    }
    let preview = file.read()?;
    // A strip is stretched to exactly one row. Match the actual cell aspect
    // ratio where available, without letting PTY reports drive allocations.
    let (w, h) = cells
        .filter(|&(w, h)| w > 0 && h >= w && h <= w.saturating_mul(3))
        .unwrap_or((8, 16));
    let cell_width = if preview.size.0 > 384 || preview.size.1 > 192 {
        16
    } else {
        w.clamp(8, 16)
    };
    let cell_height =
        ((u64::from(h) * u64::from(cell_width) + u64::from(w / 2)) / u64::from(w)) as u32;
    let pixels = preview.thumbnail(u32::from(columns) * cell_width, 12 * cell_height);
    let pixels = super::pad_to_cells(pixels.into_rgba8(), cell_width, cell_height);
    let columns = pixels.width() / cell_width;
    let mut rows = Vec::new();
    for y in 0..pixels.height() / cell_height {
        let strip =
            image::imageops::crop_imm(&pixels, 0, y * cell_height, pixels.width(), cell_height)
                .to_image();
        let mut png = std::io::Cursor::new(Vec::new());
        image::DynamicImage::ImageRgba8(strip)
            .write_to(&mut png, image::ImageFormat::Png)
            .ok()?;
        let data = STANDARD.encode(png.into_inner());
        let payload = format!(
            "\x1b]1337;File=inline=1;width={columns};height=1;preserveAspectRatio=0:{data}\x07"
        );
        rows.push(raster_row(
            Line::default(),
            columns as u16,
            payload.into_bytes(),
        ));
    }
    Some(rows)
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
        lines.push(raster_row(line, image.columns, payload));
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
    let inline = crate::terminal_capabilities::images::scrollback_inline_images();
    let protocol = crate::terminal_capabilities::images::detect_pet_image_support().protocol();
    let cells = crate::tui::image_cells::terminal_cell_size();
    for path in paths {
        if !path.is_absolute() {
            continue;
        }
        let Some(file) = ImageFile::at(&path) else {
            continue;
        };
        let rows = if inline {
            iterm_rows(&file, width, cells)
        } else {
            protocol
                .filter(|p| *p != ImageProtocol::KittyLocalFile)
                .and_then(|protocol| raster(&file, width, protocol, cells))
        };
        if let Some(rows) = rows {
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
    fn patched_iterm_png_rows_are_bounded_padded_and_cursor_neutral() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("private.png");
        image::RgbaImage::from_fn(49, 17, |_, y| Rgba([y as u8, 70, 40, 255]))
            .save(&path)
            .unwrap();
        let file = ImageFile::at(&path).unwrap();
        assert!(iterm_rows(&file, 3, None).is_none());
        let rows = iterm_rows(&file, 80, None).unwrap();
        assert_eq!(rows.len(), 2);
        for (i, row) in rows.into_iter().enumerate() {
            assert_eq!(row.line.width(), 0);
            let strip = row.source.unwrap().raster.unwrap();
            let mut bytes = Vec::new();
            strip.write(&mut bytes, 8).unwrap();
            assert!(bytes.is_empty());
            strip.write(&mut bytes, 80).unwrap();
            let wire = String::from_utf8(bytes).unwrap();
            let body = wire
                .strip_prefix(
                    "\x1b7\x1b[3G\x1b]1337;File=inline=1;width=7;height=1;preserveAspectRatio=0:",
                )
                .unwrap()
                .strip_suffix("\x07\x1b8")
                .unwrap();
            let png = STANDARD.decode(body).unwrap();
            let pixels = image::load_from_memory_with_format(&png, image::ImageFormat::Png)
                .unwrap()
                .into_rgba8();
            assert_eq!(pixels.dimensions(), (56, 16));
            assert_eq!(pixels.get_pixel(0, 0)[0], (16 * i) as u8);
            assert_eq!(pixels.get_pixel(49, 0)[3], 0);
            if i == 1 {
                assert_eq!(pixels.get_pixel(0, 1)[3], 0);
            }
        }
        let reported = iterm_rows(&file, 80, Some((10, 23))).unwrap();
        assert_eq!(reported.len(), 1);
        assert_eq!(
            reported[0]
                .source
                .as_ref()
                .unwrap()
                .raster
                .as_ref()
                .unwrap()
                .columns,
            5
        );
        assert_eq!(iterm_rows(&file, 80, Some((0, 0))).unwrap().len(), 2);
        image::RgbaImage::new(1600, 800).save(&path).unwrap();
        let rows = iterm_rows(&ImageFile::at(&path).unwrap(), 200, None).unwrap();
        assert_eq!(rows.len(), 12);
        assert!(rows.iter().all(|row| {
            let strip = row.source.as_ref().unwrap().raster.as_ref().unwrap();
            strip.columns <= 48 && strip.payload.len() < 210_000
        }));
    }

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
