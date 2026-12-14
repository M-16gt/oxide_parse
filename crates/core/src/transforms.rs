//! Pure static decoding and literal parsing transformations (`base64_decode`, `parse_data_uri`, `url_decode`,
//! `hex_decode`, `decode_jwt_unverified`, `js_string`, `js_call`).
//!
//! No network IO, no script evaluation, and error messages never echo input payloads or token values.
use crate::value::Value;
use indexmap::IndexMap;

/// Hard upper bound for decoded byte buffers in transform ops (16 MiB).
pub const MAX_TRANSFORM_BYTES: usize = 16 * 1024 * 1024;
/// Default safety limit when `max_bytes` is omitted (1 MiB).
pub const DEFAULT_MAX_BYTES: usize = 1024 * 1024;

pub(crate) fn clamp_max_bytes(max_bytes: Option<usize>) -> Result<usize, String> {
    match max_bytes {
        None => Ok(DEFAULT_MAX_BYTES),
        Some(0) => Err("max_bytes must be >= 1".to_string()),
        Some(n) if n > MAX_TRANSFORM_BYTES => {
            Err(format!("max_bytes ({n}) exceeds safety limit ({MAX_TRANSFORM_BYTES})"))
        }
        Some(n) => Ok(n),
    }
}

pub(crate) fn decode_bytes_to_string(bytes: &[u8], encoding: &str) -> Result<String, String> {
    let enc = encoding.trim().to_ascii_lowercase();
    match enc.as_str() {
        "utf-8" | "utf8" => std::str::from_utf8(bytes)
            .map(str::to_string)
            .map_err(|_| "invalid UTF-8 byte sequence".to_string()),
        "ascii" | "us-ascii" => {
            if bytes.is_ascii() {
                Ok(String::from_utf8_lossy(bytes).into_owned())
            } else {
                Err("non-ASCII byte in ascii decode".to_string())
            }
        }
        "latin-1" | "latin1" | "iso-8859-1" | "iso8859-1" => {
            Ok(bytes.iter().map(|&b| char::from(b)).collect())
        }
        _ => Err(format!("unsupported text encoding {encoding:?}")),
    }
}

fn b64_val(b: u8, urlsafe: bool) -> Option<u8> {
    match b {
        b'A'..=b'Z' => Some(b - b'A'),
        b'a'..=b'z' => Some(b - b'a' + 26),
        b'0'..=b'9' => Some(b - b'0' + 52),
        b'+' if !urlsafe => Some(62),
        b'/' if !urlsafe => Some(63),
        b'-' if urlsafe => Some(62),
        b'_' if urlsafe => Some(63),
        _ => None,
    }
}

pub(crate) fn decode_base64_bytes(
    input: &str,
    urlsafe: bool,
    strict_padding: bool,
    ignore_whitespace: bool,
    max_bytes: usize,
) -> Result<Vec<u8>, String> {
    if input.is_empty() {
        return Ok(Vec::new());
    }
    if !input.is_ascii() {
        return Err("base64: non-ASCII character in input".to_string());
    }
    let raw_bytes = input.as_bytes();
    let cleaned: std::borrow::Cow<'_, [u8]> = if ignore_whitespace && raw_bytes.iter().any(u8::is_ascii_whitespace) {
        std::borrow::Cow::Owned(raw_bytes.iter().copied().filter(|b| !b.is_ascii_whitespace()).collect())
    } else {
        std::borrow::Cow::Borrowed(raw_bytes)
    };
    let raw: &[u8] = &cleaned;
    if raw.is_empty() {
        return Ok(Vec::new());
    }
    let pad = raw.iter().rev().take_while(|&&c| c == b'=').count();
    if pad > 2 {
        return Err("base64: excessive padding".to_string());
    }
    let body = &raw[..raw.len() - pad];
    if body.contains(&b'=') {
        return Err("base64: unexpected '=' inside data".to_string());
    }
    let total_len = raw.len();
    if strict_padding && total_len % 4 != 0 {
        return Err("base64: invalid length or missing padding".to_string());
    }
    if pad > 0 && total_len % 4 != 0 {
        return Err("base64: padded length must be a multiple of 4".to_string());
    }
    if body.len() % 4 == 1 {
        return Err("base64: invalid data length".to_string());
    }

    let est_out = (body.len() / 4) * 3
        + match body.len() % 4 {
            2 => 1,
            3 => 2,
            _ => 0,
        };
    if est_out > max_bytes {
        return Err(format!("base64: decoded size exceeds limit of {max_bytes} bytes"));
    }

    let mut out = Vec::with_capacity(est_out);
    let mut chunks = body.chunks_exact(4);
    for chunk in chunks.by_ref() {
        let a = b64_val(chunk[0], urlsafe).ok_or_else(|| "base64: invalid character".to_string())?;
        let b = b64_val(chunk[1], urlsafe).ok_or_else(|| "base64: invalid character".to_string())?;
        let c = b64_val(chunk[2], urlsafe).ok_or_else(|| "base64: invalid character".to_string())?;
        let d = b64_val(chunk[3], urlsafe).ok_or_else(|| "base64: invalid character".to_string())?;
        let n = ((a as u32) << 18) | ((b as u32) << 12) | ((c as u32) << 6) | (d as u32);
        out.push(((n >> 16) & 0xff) as u8);
        out.push(((n >> 8) & 0xff) as u8);
        out.push((n & 0xff) as u8);
    }
    let rem = chunks.remainder();
    match rem.len() {
        0 => {}
        2 => {
            let a = b64_val(rem[0], urlsafe).ok_or_else(|| "base64: invalid character".to_string())?;
            let b = b64_val(rem[1], urlsafe).ok_or_else(|| "base64: invalid character".to_string())?;
            if strict_padding && (b & 0x0f) != 0 {
                return Err("base64: non-zero trailing pad bits".to_string());
            }
            out.push((a << 2) | (b >> 4));
        }
        3 => {
            let a = b64_val(rem[0], urlsafe).ok_or_else(|| "base64: invalid character".to_string())?;
            let b = b64_val(rem[1], urlsafe).ok_or_else(|| "base64: invalid character".to_string())?;
            let c = b64_val(rem[2], urlsafe).ok_or_else(|| "base64: invalid character".to_string())?;
            if strict_padding && (c & 0x03) != 0 {
                return Err("base64: non-zero trailing pad bits".to_string());
            }
            out.push((a << 2) | (b >> 4));
            out.push(((b & 0x0f) << 4) | (c >> 2));
        }
        _ => return Err("base64: invalid trailing chunk".to_string()),
    }
    Ok(out)
}

pub(crate) fn base64_decode_str(
    input: &str,
    urlsafe: bool,
    strict_padding: bool,
    encoding: &str,
    max_bytes: usize,
) -> Result<String, String> {
    let bytes = decode_base64_bytes(input, urlsafe, strict_padding, true, max_bytes)?;
    decode_bytes_to_string(&bytes, encoding)
}

fn from_hex_byte(hi: u8, lo: u8) -> Option<u8> {
    let h = match hi {
        b'0'..=b'9' => hi - b'0',
        b'a'..=b'f' => hi - b'a' + 10,
        b'A'..=b'F' => hi - b'A' + 10,
        _ => return None,
    };
    let l = match lo {
        b'0'..=b'9' => lo - b'0',
        b'a'..=b'f' => lo - b'a' + 10,
        b'A'..=b'F' => lo - b'A' + 10,
        _ => return None,
    };
    Some((h << 4) | l)
}

pub(crate) fn url_decode_str(
    input: &str,
    form_mode: bool,
    encoding: &str,
    max_bytes: usize,
) -> Result<String, String> {
    let b = input.as_bytes();
    let mut out = Vec::with_capacity(b.len().min(max_bytes));
    let mut i = 0usize;
    while i < b.len() {
        let ch = b[i];
        let byte = if ch == b'%' {
            if i + 2 >= b.len() {
                return Err("url_decode: incomplete percent escape".to_string());
            }
            let decoded = from_hex_byte(b[i + 1], b[i + 2])
                .ok_or_else(|| "url_decode: invalid hex escape".to_string())?;
            i += 3;
            decoded
        } else if form_mode && ch == b'+' {
            i += 1;
            b' '
        } else {
            i += 1;
            ch
        };
        if out.len() >= max_bytes {
            return Err(format!("url_decode: decoded size exceeds limit of {max_bytes} bytes"));
        }
        out.push(byte);
    }
    decode_bytes_to_string(&out, encoding)
}

pub(crate) fn hex_decode_str(input: &str, encoding: &str, max_bytes: usize) -> Result<String, String> {
    let b = input.as_bytes();
    if b.len() % 2 != 0 {
        return Err("hex_decode: odd-length hex string".to_string());
    }
    let n = b.len() / 2;
    if n > max_bytes {
        return Err(format!("hex_decode: decoded size exceeds limit of {max_bytes} bytes"));
    }
    let mut out = Vec::with_capacity(n);
    for pair in b.chunks_exact(2) {
        let val = from_hex_byte(pair[0], pair[1])
            .ok_or_else(|| "hex_decode: invalid hex character".to_string())?;
        out.push(val);
    }
    decode_bytes_to_string(&out, encoding)
}

pub(crate) fn decode_jwt_unverified(input: &str, max_bytes: usize) -> Result<Value, String> {
    let mut parts = input.split('.');
    let h = parts.next().ok_or_else(|| "decode_jwt_unverified: invalid token segments".to_string())?;
    let p = parts.next().ok_or_else(|| "decode_jwt_unverified: invalid token segments".to_string())?;
    let sig = parts.next().ok_or_else(|| "decode_jwt_unverified: invalid token segments".to_string())?;
    if parts.next().is_some() || h.is_empty() || p.is_empty() || sig.bytes().any(|b| b.is_ascii_whitespace()) {
        return Err("decode_jwt_unverified: expected 3 dot-separated JWS segments".to_string());
    }
    let h_bytes = decode_base64_bytes(h, true, false, false, max_bytes)
        .map_err(|_| "decode_jwt_unverified: invalid header encoding".to_string())?;
    let h_str = decode_bytes_to_string(&h_bytes, "utf-8")
        .map_err(|_| "decode_jwt_unverified: invalid header encoding".to_string())?;
    let p_bytes = decode_base64_bytes(p, true, false, false, max_bytes)
        .map_err(|_| "decode_jwt_unverified: invalid payload encoding".to_string())?;
    let p_str = decode_bytes_to_string(&p_bytes, "utf-8")
        .map_err(|_| "decode_jwt_unverified: invalid payload encoding".to_string())?;
    let h_json: serde_json::Value = serde_json::from_str(&h_str)
        .map_err(|_| "decode_jwt_unverified: header is not a valid JSON object".to_string())?;
    let p_json: serde_json::Value = serde_json::from_str(&p_str)
        .map_err(|_| "decode_jwt_unverified: payload is not a valid JSON object".to_string())?;
    if !h_json.is_object() || !p_json.is_object() {
        return Err("decode_jwt_unverified: header and payload must be JSON objects".to_string());
    }
    let mut map = IndexMap::new();
    map.insert("header".to_string(), Value::from_json(h_json));
    map.insert("payload".to_string(), Value::from_json(p_json));
    map.insert("verified".to_string(), Value::Bool(false));
    map.insert("has_signature".to_string(), Value::Bool(!sig.is_empty()));
    map.insert(
        "warning".to_string(),
        Value::Str("unverified_jws_signature_not_checked".to_string()),
    );
    Ok(Value::Map(map))
}

fn inspect_image_header(bytes: &[u8]) -> (Option<&'static str>, Option<u32>, Option<u32>) {
    // PNG signature + IHDR dimensions
    if bytes.len() >= 24 && &bytes[0..8] == b"\x89PNG\r\n\x1a\n" && &bytes[12..16] == b"IHDR" {
        let w = u32::from_be_bytes([bytes[16], bytes[17], bytes[18], bytes[19]]);
        let h = u32::from_be_bytes([bytes[20], bytes[21], bytes[22], bytes[23]]);
        return (Some("png"), Some(w), Some(h));
    }
    // GIF87a / GIF89a
    if bytes.len() >= 10 && (&bytes[0..6] == b"GIF87a" || &bytes[0..6] == b"GIF89a") {
        let w = u16::from_le_bytes([bytes[6], bytes[7]]) as u32;
        let h = u16::from_le_bytes([bytes[8], bytes[9]]) as u32;
        return (Some("gif"), Some(w), Some(h));
    }
    // WebP (RIFF....WEBP)
    if bytes.len() >= 16 && &bytes[0..4] == b"RIFF" && &bytes[8..12] == b"WEBP" {
        let chunk = &bytes[12..16];
        if chunk == b"VP8X" && bytes.len() >= 30 {
            let w = 1 + (bytes[24] as u32 | ((bytes[25] as u32) << 8) | ((bytes[26] as u32) << 16));
            let h = 1 + (bytes[27] as u32 | ((bytes[28] as u32) << 8) | ((bytes[29] as u32) << 16));
            return (Some("webp"), Some(w), Some(h));
        }
        if chunk == b"VP8L" && bytes.len() >= 25 && bytes[20] == 0x2f {
            let b0 = bytes[21] as u32;
            let b1 = bytes[22] as u32;
            let b2 = bytes[23] as u32;
            let b3 = bytes[24] as u32;
            let bits = b0 | (b1 << 8) | (b2 << 16) | (b3 << 24);
            let w = (bits & 0x3fff) + 1;
            let h = ((bits >> 14) & 0x3fff) + 1;
            return (Some("webp"), Some(w), Some(h));
        }
        if chunk == b"VP8 " && bytes.len() >= 30 && &bytes[23..26] == b"\x9d\x01\x2a" {
            let w = (u16::from_le_bytes([bytes[26], bytes[27]]) & 0x3fff) as u32;
            let h = (u16::from_le_bytes([bytes[28], bytes[29]]) & 0x3fff) as u32;
            return (Some("webp"), Some(w), Some(h));
        }
        return (Some("webp"), None, None);
    }
    // JPEG SOI + SOFn scan
    if bytes.len() >= 4 && bytes[0] == 0xff && bytes[1] == 0xd8 {
        let mut i = 2usize;
        while i + 3 < bytes.len() {
            if bytes[i] != 0xff {
                i += 1;
                continue;
            }
            while i < bytes.len() && bytes[i] == 0xff {
                i += 1;
            }
            if i >= bytes.len() {
                break;
            }
            let marker = bytes[i];
            i += 1;
            if marker == 0xd8 || marker == 0xd9 || marker == 0x00 || (0xd0..=0xd7).contains(&marker) {
                continue;
            }
            if marker == 0xda {
                break;
            }
            if i + 1 >= bytes.len() {
                break;
            }
            let seg_len = u16::from_be_bytes([bytes[i], bytes[i + 1]]) as usize;
            if seg_len < 2 || i + seg_len > bytes.len() {
                break;
            }
            let is_sof = matches!(marker, 0xc0..=0xc3 | 0xc5..=0xc7 | 0xc9..=0xcb | 0xcd..=0xcf);
            if is_sof && seg_len >= 7 {
                let h = u16::from_be_bytes([bytes[i + 3], bytes[i + 4]]) as u32;
                let w = u16::from_be_bytes([bytes[i + 5], bytes[i + 6]]) as u32;
                return (Some("jpeg"), Some(w), Some(h));
            }
            i += seg_len;
        }
        return (Some("jpeg"), None, None);
    }
    (None, None, None)
}

pub(crate) fn parse_data_uri(
    input: &str,
    encoding: Option<&str>,
    verify_format: bool,
    max_bytes: usize,
) -> Result<Value, String> {
    let trimmed = input.trim();
    if trimmed.len() < 5 || !trimmed[..5].eq_ignore_ascii_case("data:") {
        return Err("parse_data_uri: expected `data:` URI".to_string());
    }
    let after = &trimmed[5..];
    let (meta_raw, payload_raw) = after
        .split_once(',')
        .ok_or_else(|| "parse_data_uri: missing comma separator".to_string())?;

    let mut segs: Vec<&str> = if meta_raw.is_empty() {
        Vec::new()
    } else {
        meta_raw.split(';').collect()
    };
    let is_base64 = segs
        .last()
        .map_or(false, |s| s.trim().eq_ignore_ascii_case("base64"));
    if is_base64 {
        segs.pop();
    }

    let mut mime = "text/plain".to_string();
    let mut charset: Option<String> = None;
    for (idx, seg) in segs.iter().enumerate() {
        let s = seg.trim();
        if idx == 0 && !s.contains('=') {
            if !s.is_empty() {
                mime = s.to_ascii_lowercase();
            }
            continue;
        }
        if let Some((k, v)) = s.split_once('=') {
            if k.trim().eq_ignore_ascii_case("charset") {
                let cv = v.trim().trim_matches(|c| c == '"' || c == '\'');
                if !cv.is_empty() {
                    charset = Some(cv.to_string());
                }
            }
        }
    }

    let bytes = if is_base64 {
        decode_base64_bytes(payload_raw, false, false, true, max_bytes)?
    } else {
        // Non-base64 data URIs use percent-encoding cleanly into raw bytes
        let b = payload_raw.as_bytes();
        let mut raw_out = Vec::with_capacity(b.len().min(max_bytes));
        let mut i = 0usize;
        while i < b.len() {
            let byte = if b[i] == b'%' {
                if i + 2 >= b.len() {
                    return Err("parse_data_uri: incomplete percent escape".to_string());
                }
                let dec = from_hex_byte(b[i + 1], b[i + 2])
                    .ok_or_else(|| "parse_data_uri: invalid percent escape".to_string())?;
                i += 3;
                dec
            } else {
                let c = b[i];
                i += 1;
                c
            };
            if raw_out.len() >= max_bytes {
                return Err(format!("parse_data_uri: decoded size exceeds limit of {max_bytes} bytes"));
            }
            raw_out.push(byte);
        }
        raw_out
    };

    let (detected_fmt, width, height) = inspect_image_header(&bytes);
    let valid_format = if let Some(sub) = mime.strip_prefix("image/") {
        let decl = sub.split('+').next().unwrap_or("");
        let norm_decl = match decl {
            "jpg" => "jpeg",
            other => other,
        };
        Some(detected_fmt == Some(norm_decl))
    } else {
        None
    };

    if verify_format && valid_format == Some(false) {
        return Err(format!(
            "parse_data_uri: payload bytes do not match declared MIME `{mime}`"
        ));
    }

    let text_enc = encoding.or_else(|| {
        if !is_base64 && mime.starts_with("text/") {
            Some(charset.as_deref().unwrap_or("utf-8"))
        } else {
            None
        }
    });
    let decoded_text = match text_enc {
        Some(enc) => Some(decode_bytes_to_string(&bytes, enc)?),
        None => None,
    };

    let mut out = IndexMap::new();
    out.insert("mime".to_string(), Value::Str(mime));
    out.insert(
        "charset".to_string(),
        charset.map(Value::Str).unwrap_or(Value::Null),
    );
    out.insert("base64".to_string(), Value::Bool(is_base64));
    out.insert("size".to_string(), Value::Int(bytes.len() as i64));
    out.insert(
        "text".to_string(),
        decoded_text.map(Value::Str).unwrap_or(Value::Null),
    );
    out.insert(
        "detected_format".to_string(),
        detected_fmt.map(|f| Value::Str(f.to_string())).unwrap_or(Value::Null),
    );
    out.insert(
        "valid_format".to_string(),
        valid_format.map(Value::Bool).unwrap_or(Value::Null),
    );
    out.insert("width".to_string(), width.map(|w| Value::Int(w as i64)).unwrap_or(Value::Null));
    out.insert("height".to_string(), height.map(|h| Value::Int(h as i64)).unwrap_or(Value::Null));
    Ok(Value::Map(out))
}

fn hex_n(it: &mut std::str::Chars<'_>, n: usize) -> Option<u32> {
    let mut v = 0u32;
    for _ in 0..n {
        v = v * 16 + it.next()?.to_digit(16)?;
    }
    Some(v)
}

fn parse_js_quoted_literal(s: &str, max_bytes: usize) -> Result<(String, usize), String> {
    let mut it = s.chars();
    let q = it.next().ok_or_else(|| "empty string literal".to_string())?;
    if q != '\'' && q != '"' && q != '`' {
        return Err("expected JS string literal".to_string());
    }
    let total_start = s.len();
    let mut out = String::new();
    while let Some(c) = it.next() {
        if c == q {
            let consumed = total_start - it.as_str().len();
            return Ok((out, consumed));
        }
        if q == '`' && c == '$' && it.as_str().starts_with('{') {
            return Err("template string interpolation `${...}` is not supported statically".to_string());
        }
        if c != '\\' {
            if out.len() + c.len_utf8() > max_bytes {
                return Err(format!("decoded string exceeds limit of {max_bytes} bytes"));
            }
            out.push(c);
            continue;
        }
        let esc = it.next().ok_or_else(|| "unterminated escape in JS string".to_string())?;
        let push_ch = match esc {
            'n' => '\n',
            'r' => '\r',
            't' => '\t',
            'b' => '\u{8}',
            'f' => '\u{c}',
            'v' => '\u{b}',
            '0' => '\0',
            '\'' => '\'',
            '"' => '"',
            '`' => '`',
            '\\' => '\\',
            '/' => '/',
            '\n' => continue,
            '\r' => {
                if it.as_str().starts_with('\n') {
                    it.next();
                }
                continue;
            }
            'x' => {
                let code = hex_n(&mut it, 2).ok_or_else(|| "invalid \\x escape".to_string())?;
                char::from_u32(code).unwrap_or('\u{fffd}')
            }
            'u' => {
                if it.as_str().starts_with('{') {
                    it.next();
                    let rest = it.as_str();
                    let end = rest.find('}').ok_or_else(|| "unterminated \\u{...} escape".to_string())?;
                    let hex_slice = &rest[..end];
                    if hex_slice.is_empty() || hex_slice.len() > 6 {
                        return Err("invalid \\u{...} escape".to_string());
                    }
                    let code = u32::from_str_radix(hex_slice, 16)
                        .map_err(|_| "invalid \\u{...} hex digits".to_string())?;
                    for _ in 0..=end {
                        it.next();
                    }
                    char::from_u32(code).ok_or_else(|| "out-of-range Unicode scalar".to_string())?
                } else {
                    let hi = hex_n(&mut it, 4).ok_or_else(|| "invalid \\u escape".to_string())?;
                    if (0xD800..0xDC00).contains(&hi) {
                        let mut look = it.clone();
                        if look.next() == Some('\\') && look.next() == Some('u') {
                            if let Some(lo) = hex_n(&mut look, 4) {
                                if (0xDC00..0xE000).contains(&lo) {
                                    it = look;
                                    let combined = 0x10000 + ((hi - 0xD800) << 10) + (lo - 0xDC00);
                                    let ch = char::from_u32(combined).unwrap_or('\u{fffd}');
                                    if out.len() + ch.len_utf8() > max_bytes {
                                        return Err(format!("decoded string exceeds limit of {max_bytes} bytes"));
                                    }
                                    out.push(ch);
                                    continue;
                                }
                            }
                        }
                        '\u{fffd}'
                    } else {
                        char::from_u32(hi).unwrap_or('\u{fffd}')
                    }
                }
            }
            other => other,
        };
        if out.len() + push_ch.len_utf8() > max_bytes {
            return Err(format!("decoded string exceeds limit of {max_bytes} bytes"));
        }
        out.push(push_ch);
    }
    Err("unterminated JS string literal".to_string())
}

fn ident_char(c: char) -> bool {
    c.is_alphanumeric() || c == '_' || c == '$'
}

fn js_line_end(c: char) -> bool {
    matches!(c, '\n' | '\r' | '\u{2028}' | '\u{2029}')
}

// Keep line breaks for automatic semicolon insertion, including inside comments.
fn skip_js_trivia(mut s: &str) -> Result<(&str, bool), String> {
    let mut newline = false;
    loop {
        let rest = s.trim_start();
        newline |= s[..s.len() - rest.len()].contains(js_line_end);
        if let Some(line) = rest.strip_prefix("//") {
            s = &line[line.find(js_line_end).unwrap_or(line.len())..];
        } else if let Some(block) = rest.strip_prefix("/*") {
            let (comment, tail) = block.split_once("*/").ok_or("unterminated JS comment")?;
            newline |= comment.contains(js_line_end);
            s = tail;
        } else {
            return Ok((rest, newline));
        }
    }
}

fn find_js_assignment<'a>(mut text: &'a str, var: &str) -> Result<&'a str, String> {
    let mut member = false;
    loop {
        let (s, _) = skip_js_trivia(text)?;
        let Some(c) = s.chars().next() else {
            return Err(format!("assignment to {var:?} not found"));
        };
        if matches!(c, '\'' | '"' | '\x60') {
            // Skip unrelated strings without treating their contents as code.
            let mut chars = s[1..].chars();
            loop {
                match chars.next() {
                    Some(ch) if ch == c => break,
                    Some('\\') => { chars.next(); }
                    Some('$') if c == '\x60' && chars.as_str().starts_with('{') => {
                        return Err("unsupported template interpolation before assignment".into());
                    }
                    Some(_) => {}
                    None => return Err("unterminated JS string".into()),
                }
            }
            text = chars.as_str();
        } else if ident_char(c) {
            if !member {
                if let Some(rest) = s.strip_prefix(var) {
                    let (rest, _) = skip_js_trivia(rest)?;
                    if let Some(rhs) = rest.strip_prefix('=') {
                        if !rhs.starts_with(['=', '>']) {
                            return Ok(skip_js_trivia(rhs)?.0);
                        }
                    }
                }
            }
            text = &s[s.find(|ch| !ident_char(ch)).unwrap_or(s.len())..];
        } else if c == '/' {
            // Distinguishing division from a regexp needs a JS expression parser.
            return Err("ambiguous slash before JS assignment".into());
        } else {
            text = &s[c.len_utf8()..];
        }
        member = c == '.';
    }
}

pub(crate) fn js_string_extract(
    input: &str,
    var: Option<&str>,
    max_bytes: usize,
) -> Result<Value, String> {
    let target = match var {
        Some(v) => find_js_assignment(input, v)?,
        None => skip_js_trivia(input)?.0,
    };
    let (lit, consumed) = parse_js_quoted_literal(target, max_bytes)?;
    let (tail, newline) = skip_js_trivia(&target[consumed..])?;
    if var.is_none() {
        let rest = skip_js_trivia(tail.strip_prefix(';').unwrap_or(tail))?.0;
        if !rest.is_empty() {
            return Err("trailing tokens after string literal".into());
        }
    } else if !tail.is_empty() && !tail.starts_with([';', '}']) {
        // A line break before an operator, property access or call continues the RHS.
        let word = tail.split(|c| !ident_char(c)).next().unwrap_or_default();
        if !newline || word.is_empty() || matches!(word, "in" | "instanceof") {
            return Err("assignment value is not a static single string literal".into());
        }
    }
    Ok(Value::Str(lit))
}

fn find_matching_paren(b: &[u8], open_pos: usize) -> Option<usize> {
    let mut depth = 0i32;
    let mut i = open_pos;
    let mut in_str: Option<u8> = None;
    while i < b.len() {
        let c = b[i];
        if let Some(q) = in_str {
            if c == b'\\' {
                i += 2;
                continue;
            }
            if c == q {
                in_str = None;
            }
        } else {
            match c {
                b'\'' | b'"' | b'`' => in_str = Some(c),
                b'(' => depth += 1,
                b')' => {
                    depth -= 1;
                    if depth == 0 {
                        return Some(i);
                    }
                }
                _ => {}
            }
        }
        i += 1;
    }
    None
}

fn split_top_level(s: &str, sep: u8) -> Result<Vec<String>, String> {
    let b = s.as_bytes();
    let mut out = Vec::new();
    let mut start = 0usize;
    let mut i = 0usize;
    let mut paren = 0i32;
    let mut bracket = 0i32;
    let mut brace = 0i32;
    let mut in_str: Option<u8> = None;
    while i < b.len() {
        let c = b[i];
        if let Some(q) = in_str {
            if c == b'\\' {
                i += 2;
                continue;
            }
            if c == q {
                in_str = None;
            }
        } else {
            match c {
                b'\'' | b'"' | b'`' => in_str = Some(c),
                b'(' => paren += 1,
                b')' => paren -= 1,
                b'[' => bracket += 1,
                b']' => bracket -= 1,
                b'{' => brace += 1,
                b'}' => brace -= 1,
                _ if c == sep && paren == 0 && bracket == 0 && brace == 0 => {
                    out.push(s[start..i].to_string());
                    start = i + 1;
                }
                _ => {}
            }
        }
        i += 1;
    }
    if in_str.is_some() || paren != 0 || bracket != 0 || brace != 0 {
        return Err("unbalanced delimiter or quote in call arguments".to_string());
    }
    out.push(s[start..].to_string());
    Ok(out)
}

fn parse_static_js_arg(raw: &str) -> Result<Value, String> {
    let t = raw.trim();
    if t.is_empty() {
        return Err("empty argument".to_string());
    }
    if t.starts_with('\'') || t.starts_with('"') || t.starts_with('`') {
        let (s, consumed) = parse_js_quoted_literal(t, DEFAULT_MAX_BYTES)?;
        if !t[consumed..].trim().is_empty() {
            return Err("non-literal expression after string".to_string());
        }
        return Ok(Value::Str(s));
    }
    if t == "true" {
        return Ok(Value::Bool(true));
    }
    if t == "false" {
        return Ok(Value::Bool(false));
    }
    if t == "null" {
        return Ok(Value::Null);
    }
    if t.starts_with('[') && t.ends_with(']') {
        let inner = t[1..t.len() - 1].trim();
        if inner.is_empty() {
            return Ok(Value::List(Vec::new()));
        }
        let mut items = Vec::new();
        for part in split_top_level(inner, b',')? {
            if part.trim().is_empty() {
                continue;
            }
            items.push(parse_static_js_arg(&part)?);
        }
        return Ok(Value::List(items));
    }
    if t.starts_with('{') && t.ends_with('}') {
        let inner = t[1..t.len() - 1].trim();
        if inner.is_empty() {
            return Ok(Value::Map(IndexMap::new()));
        }
        let mut map = IndexMap::new();
        for part in split_top_level(inner, b',')? {
            if part.trim().is_empty() {
                continue;
            }
            let colon = split_top_level_colon(&part)?;
            let k_raw = part[..colon].trim();
            let v_raw = part[colon + 1..].trim();
            let key = if k_raw.starts_with('\'') || k_raw.starts_with('"') {
                let (ks, c) = parse_js_quoted_literal(k_raw, 4096)?;
                if !k_raw[c..].trim().is_empty() {
                    return Err("computed object key is not static".to_string());
                }
                ks
            } else if k_raw.chars().all(ident_char) && !k_raw.is_empty() {
                k_raw.to_string()
            } else {
                return Err("computed object key is not static".to_string());
            };
            map.insert(key, parse_static_js_arg(v_raw)?);
        }
        return Ok(Value::Map(map));
    }
    // Numeric literal (without leading zero coercion on multi-digit ints? JS doesn't allow leading-zero ints meaningfully anyway)
    if let Ok(iv) = t.parse::<i64>() {
        return Ok(Value::Int(iv));
    }
    if let Ok(fv) = t.parse::<f64>() {
        if fv.is_finite() {
            return Ok(Value::Float(fv));
        }
    }
    Err(format!("dynamic or unsupported argument expression: {t}"))
}

fn split_top_level_colon(s: &str) -> Result<usize, String> {
    let b = s.as_bytes();
    let mut i = 0usize;
    let mut in_str: Option<u8> = None;
    let mut depth = 0i32;
    while i < b.len() {
        let c = b[i];
        if let Some(q) = in_str {
            if c == b'\\' {
                i += 2;
                continue;
            }
            if c == q {
                in_str = None;
            }
        } else {
            match c {
                b'\'' | b'"' | b'`' => in_str = Some(c),
                b'(' | b'[' | b'{' => depth += 1,
                b')' | b']' | b'}' => depth -= 1,
                b':' if depth == 0 => return Ok(i),
                _ => {}
            }
        }
        i += 1;
    }
    Err("expected ':' in object literal".to_string())
}

fn make_js_call_map(
    name: Option<&str>,
    args: Vec<Value>,
    is_static: bool,
    dynamic_args: Vec<Value>,
    reason: Option<String>,
) -> Value {
    let mut m = IndexMap::new();
    m.insert("name".to_string(), name.map(|s| Value::Str(s.to_string())).unwrap_or(Value::Null));
    m.insert("args".to_string(), Value::List(args));
    m.insert("static".to_string(), Value::Bool(is_static));
    m.insert("dynamic_args".to_string(), Value::List(dynamic_args));
    m.insert("reason".to_string(), reason.map(Value::Str).unwrap_or(Value::Null));
    Value::Map(m)
}

#[derive(Debug, Clone)]
pub(crate) struct ParsedJsCall {
    pub name: String,
    pub args: Vec<Value>,
    pub is_static: bool,
    pub dynamic_args: Vec<usize>,
    pub reason: Option<String>,
}

fn is_valid_call_name(name: &str) -> bool {
    !name.is_empty()
        && name.split('.').all(|seg| {
            !seg.is_empty()
                && seg.chars().all(ident_char)
                && !seg.chars().next().map_or(false, |c| c.is_ascii_digit())
        })
}

fn parse_call_arg_list(inner: &str) -> Result<(Vec<Value>, Vec<usize>, Vec<String>), String> {
    let mut args = Vec::new();
    let mut dyn_args = Vec::new();
    let mut reasons = Vec::new();
    if !inner.is_empty() {
        let raw_args = split_top_level(inner, b',')?;
        for (idx, ra) in raw_args.into_iter().enumerate() {
            match parse_static_js_arg(&ra) {
                Ok(val) => args.push(val),
                Err(why) => {
                    args.push(Value::Null);
                    dyn_args.push(idx);
                    reasons.push(why);
                }
            }
        }
    }
    Ok((args, dyn_args, reasons))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum JsTokKind {
    Start,
    Ident,
    FunctionKw,
    PrefixKw,
    MethodPrefix,
    Literal,
    Dot,
    CloseParenOrBracket,
    OtherPunct,
}

fn skip_quoted_lit(s: &str, quote: char) -> Result<&str, String> {
    let mut chars = s[quote.len_utf8()..].chars();
    while let Some(ch) = chars.next() {
        if ch == quote {
            return Ok(chars.as_str());
        }
        if ch == '\\' {
            if chars.next().is_none() {
                return Err("unterminated escape in JS string".to_string());
            }
        }
    }
    Err("unterminated JS string literal".to_string())
}

fn skip_template_chunk(s: &str) -> Result<(&str, bool), String> {
    let mut chars = s.chars();
    while let Some(ch) = chars.next() {
        if ch == '`' {
            return Ok((chars.as_str(), false));
        }
        if ch == '\\' {
            if chars.next().is_none() {
                return Err("unterminated escape in JS template".to_string());
            }
            continue;
        }
        if ch == '$' && chars.as_str().starts_with('{') {
            return Ok((&chars.as_str()[1..], true));
        }
    }
    Err("unterminated JS template literal".to_string())
}

fn skip_regex_lit(s: &str) -> Result<&str, String> {
    let mut chars = s[1..].chars();
    let mut in_class = false;
    while let Some(ch) = chars.next() {
        if ch == '\\' {
            if chars.next().is_none() {
                return Err("unterminated escape in JS regexp".to_string());
            }
            continue;
        }
        if ch == '[' && !in_class {
            in_class = true;
        } else if ch == ']' && in_class {
            in_class = false;
        } else if ch == '/' && !in_class {
            let rest = chars.as_str();
            let flag_end = rest.find(|c: char| !ident_char(c)).unwrap_or(rest.len());
            return Ok(&rest[flag_end..]);
        } else if js_line_end(ch) {
            return Err("unterminated JS regexp literal".to_string());
        }
    }
    Err("unterminated JS regexp literal".to_string())
}

fn find_js_call_close_paren(s: &str) -> Result<usize, String> {
    let base = s.as_ptr() as usize;
    let mut cur = &s[1..];
    let mut depth = 1i32;
    let mut brace_depth = 0i32;
    let mut tpl_braces: Vec<i32> = Vec::new();
    let mut prev_kind = JsTokKind::OtherPunct;

    loop {
        let (rest, _) = skip_js_trivia(cur)?;
        let Some(c) = rest.chars().next() else {
            return Err("unclosed argument list".to_string());
        };
        if matches!(c, '\'' | '"') {
            cur = skip_quoted_lit(rest, c)?;
            prev_kind = JsTokKind::Literal;
            continue;
        }
        if c == '`' {
            let (after, is_interp) = skip_template_chunk(&rest[1..])?;
            if is_interp {
                tpl_braces.push(brace_depth);
                brace_depth += 1;
                prev_kind = JsTokKind::OtherPunct;
            } else {
                prev_kind = JsTokKind::Literal;
            }
            cur = after;
            continue;
        }
        if c == '/'
            && matches!(
                prev_kind,
                JsTokKind::Start | JsTokKind::PrefixKw | JsTokKind::MethodPrefix | JsTokKind::OtherPunct
            )
        {
            cur = skip_regex_lit(rest)?;
            prev_kind = JsTokKind::Literal;
            continue;
        }
        if ident_char(c) {
            let end = rest.find(|ch| !ident_char(ch)).unwrap_or(rest.len());
            let word = &rest[..end];
            prev_kind = if c.is_ascii_digit() {
                JsTokKind::Literal
            } else if word == "function" {
                JsTokKind::FunctionKw
            } else if matches!(
                word,
                "return"
                    | "typeof"
                    | "void"
                    | "delete"
                    | "throw"
                    | "case"
                    | "in"
                    | "instanceof"
                    | "new"
                    | "yield"
                    | "await"
                    | "of"
                    | "else"
                    | "do"
            ) {
                JsTokKind::PrefixKw
            } else {
                JsTokKind::Ident
            };
            cur = &rest[end..];
            continue;
        }
        match c {
            '(' => {
                depth += 1;
                prev_kind = JsTokKind::OtherPunct;
                cur = &rest[1..];
            }
            ')' => {
                depth -= 1;
                if depth == 0 {
                    return Ok((rest.as_ptr() as usize) - base);
                }
                prev_kind = JsTokKind::CloseParenOrBracket;
                cur = &rest[1..];
            }
            '{' => {
                brace_depth += 1;
                prev_kind = JsTokKind::MethodPrefix;
                cur = &rest[1..];
            }
            '}' => {
                brace_depth -= 1;
                if tpl_braces.last().copied() == Some(brace_depth) {
                    tpl_braces.pop();
                    let (after, is_interp) = skip_template_chunk(&rest[1..])?;
                    if is_interp {
                        tpl_braces.push(brace_depth);
                        brace_depth += 1;
                        prev_kind = JsTokKind::OtherPunct;
                    } else {
                        prev_kind = JsTokKind::Literal;
                    }
                    cur = after;
                } else {
                    prev_kind = JsTokKind::MethodPrefix;
                    cur = &rest[1..];
                }
            }
            ']' => {
                prev_kind = JsTokKind::CloseParenOrBracket;
                cur = &rest[1..];
            }
            '.' => {
                prev_kind = JsTokKind::Dot;
                cur = &rest[1..];
            }
            _ => {
                prev_kind = JsTokKind::OtherPunct;
                cur = &rest[c.len_utf8()..];
            }
        }
    }
}

fn scan_js_named_calls(input: &str, want: &str) -> Result<Vec<ParsedJsCall>, String> {
    let mut cur = input;
    let mut brace_depth = 0i32;
    let mut tpl_braces: Vec<i32> = Vec::new();
    let mut prev_kind = JsTokKind::Start;
    let mut calls = Vec::new();

    loop {
        let (rest, _) = skip_js_trivia(cur)?;
        let Some(c) = rest.chars().next() else {
            break;
        };
        if matches!(c, '\'' | '"') {
            cur = skip_quoted_lit(rest, c)?;
            prev_kind = JsTokKind::Literal;
            continue;
        }
        if c == '`' {
            let (after, is_interp) = skip_template_chunk(&rest[1..])?;
            if is_interp {
                tpl_braces.push(brace_depth);
                brace_depth += 1;
                prev_kind = JsTokKind::OtherPunct;
            } else {
                prev_kind = JsTokKind::Literal;
            }
            cur = after;
            continue;
        }
        if c == '/'
            && matches!(
                prev_kind,
                JsTokKind::Start | JsTokKind::PrefixKw | JsTokKind::MethodPrefix | JsTokKind::OtherPunct
            )
        {
            cur = skip_regex_lit(rest)?;
            prev_kind = JsTokKind::Literal;
            continue;
        }
        if ident_char(c) {
            if c.is_ascii_digit() {
                let end = rest.find(|ch| !ident_char(ch)).unwrap_or(rest.len());
                prev_kind = JsTokKind::Literal;
                cur = &rest[end..];
                continue;
            }
            let first_end = rest.find(|ch| !ident_char(ch)).unwrap_or(rest.len());
            let first_word = &rest[..first_end];
            let mut chain = first_word.to_string();
            let mut after_chain = &rest[first_end..];
            let mut segs = 1usize;
            while let Ok((after_ws, _)) = skip_js_trivia(after_chain) {
                let Some(dot_rest) = after_ws.strip_prefix('.') else {
                    break;
                };
                let Ok((seg_start, _)) = skip_js_trivia(dot_rest) else {
                    break;
                };
                let Some(sc) = seg_start.chars().next() else {
                    break;
                };
                if !ident_char(sc) || sc.is_ascii_digit() {
                    break;
                }
                let seg_end = seg_start.find(|ch| !ident_char(ch)).unwrap_or(seg_start.len());
                chain.push('.');
                chain.push_str(&seg_start[..seg_end]);
                after_chain = &seg_start[seg_end..];
                segs += 1;
            }

            if prev_kind != JsTokKind::Dot && prev_kind != JsTokKind::FunctionKw && chain == want {
                if let Ok((after_call_ws, _)) = skip_js_trivia(after_chain) {
                    if after_call_ws.starts_with('(') {
                        let close = find_js_call_close_paren(after_call_ws)?;
                        let (after_close, _) = skip_js_trivia(&after_call_ws[close + 1..])?;
                        let is_method_def =
                            prev_kind == JsTokKind::MethodPrefix && after_close.starts_with('{');
                        if !is_method_def {
                            let inner = after_call_ws[1..close].trim();
                            let (args, dyn_args, reasons) = parse_call_arg_list(inner)?;
                            calls.push(ParsedJsCall {
                                name: want.to_string(),
                                args,
                                is_static: dyn_args.is_empty(),
                                dynamic_args: dyn_args,
                                reason: if reasons.is_empty() {
                                    None
                                } else {
                                    Some(reasons.join("; "))
                                },
                            });
                            prev_kind = JsTokKind::OtherPunct;
                            cur = &after_call_ws[1..];
                            continue;
                        }
                    }
                }
            }

            prev_kind = if segs == 1 && first_word == "function" {
                JsTokKind::FunctionKw
            } else if segs == 1
                && matches!(
                    first_word,
                    "return"
                        | "typeof"
                        | "void"
                        | "delete"
                        | "throw"
                        | "case"
                        | "in"
                        | "instanceof"
                        | "new"
                        | "yield"
                        | "await"
                        | "of"
                        | "else"
                        | "do"
                )
            {
                JsTokKind::PrefixKw
            } else if segs == 1 && matches!(first_word, "static" | "async" | "get" | "set") {
                JsTokKind::MethodPrefix
            } else {
                JsTokKind::Ident
            };
            cur = after_chain;
            continue;
        }
        match c {
            '*' if prev_kind == JsTokKind::FunctionKw => {
                cur = &rest[1..];
            }
            '{' => {
                brace_depth += 1;
                prev_kind = JsTokKind::MethodPrefix;
                cur = &rest[1..];
            }
            '}' => {
                brace_depth -= 1;
                if tpl_braces.last().copied() == Some(brace_depth) {
                    tpl_braces.pop();
                    let (after, is_interp) = skip_template_chunk(&rest[1..])?;
                    if is_interp {
                        tpl_braces.push(brace_depth);
                        brace_depth += 1;
                        prev_kind = JsTokKind::OtherPunct;
                    } else {
                        prev_kind = JsTokKind::Literal;
                    }
                    cur = after;
                } else {
                    prev_kind = JsTokKind::MethodPrefix;
                    cur = &rest[1..];
                }
            }
            ',' | ';' => {
                prev_kind = JsTokKind::MethodPrefix;
                cur = &rest[1..];
            }
            ')' | ']' => {
                prev_kind = JsTokKind::CloseParenOrBracket;
                cur = &rest[1..];
            }
            '.' => {
                prev_kind = JsTokKind::Dot;
                cur = &rest[1..];
            }
            _ => {
                prev_kind = JsTokKind::OtherPunct;
                cur = &rest[c.len_utf8()..];
            }
        }
    }
    Ok(calls)
}

pub(crate) fn parse_js_calls(input: &str) -> Result<Vec<ParsedJsCall>, String> {
    let mut s = input.trim();
    if s.len() >= 11 && s[..11].eq_ignore_ascii_case("javascript:") {
        s = s[11..].trim_start();
    }
    let mut calls = Vec::new();
    let stmts = split_top_level(s, b';')?;
    for raw_stmt in stmts {
        let mut st = raw_stmt.trim();
        if st.is_empty() {
            continue;
        }
        if let Some(rest) = st.strip_prefix("return") {
            if rest.is_empty() || rest.starts_with(char::is_whitespace) {
                st = rest.trim_start();
            }
        }
        if let Some(open) = st.find('(') {
            let fn_name = st[..open].trim();
            if !is_valid_call_name(fn_name) {
                return Err("not a static function call".to_string());
            }
            let close = find_matching_paren(st.as_bytes(), open)
                .ok_or_else(|| "unclosed argument list".to_string())?;
            if !st[close + 1..].trim().is_empty() {
                return Err("chained or trailing expression after call".to_string());
            }
            let inner = st[open + 1..close].trim();
            let (args, dyn_args, reasons) = parse_call_arg_list(inner)?;
            calls.push(ParsedJsCall {
                name: fn_name.to_string(),
                args,
                is_static: dyn_args.is_empty(),
                dynamic_args: dyn_args,
                reason: if reasons.is_empty() { None } else { Some(reasons.join("; ")) },
            });
        } else {
            return Err("statement is not a static function call".to_string());
        }
    }
    Ok(calls)
}

pub(crate) fn js_call_value(input: &str, name_filter: Option<&str>) -> Value {
    let parsed = match parse_js_calls(input) {
        Ok(calls) => Ok(calls),
        Err(why) => match name_filter {
            Some(want) if is_valid_call_name(want) => scan_js_named_calls(input, want),
            _ => Err(why),
        },
    };
    match parsed {
        Err(why) => make_js_call_map(None, Vec::new(), false, Vec::new(), Some(why)),
        Ok(mut calls) => {
            if let Some(want) = name_filter {
                calls.retain(|c| c.name == want);
                if calls.is_empty() {
                    return Value::Null;
                }
                if calls.len() > 1 {
                    return make_js_call_map(
                        Some(want),
                        Vec::new(),
                        false,
                        Vec::new(),
                        Some("multiple matching calls".to_string()),
                    );
                }
            } else if calls.is_empty() {
                return make_js_call_map(None, Vec::new(), false, Vec::new(), Some("no call found".to_string()));
            } else if calls.len() > 1 {
                return make_js_call_map(
                    None,
                    Vec::new(),
                    false,
                    Vec::new(),
                    Some("multiple calls found; specify name".to_string()),
                );
            }
            let c = calls.swap_remove(0);
            let dyns = c.dynamic_args.into_iter().map(|i| Value::Int(i as i64)).collect();
            make_js_call_map(Some(&c.name), c.args, c.is_static, dyns, c.reason)
        }
    }
}
