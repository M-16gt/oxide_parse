//! Compact `TagId(u8)` interning and static HTML5 tree-builder flags.

#[repr(transparent)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub(crate) struct TagId(pub u8);

// Tree-construction bitflags (indexed by `TagId.0`).
pub(crate) const F_CLOSES_P: u32 = 1;
pub(crate) const F_LI: u32 = 1 << 1;
pub(crate) const F_DT_DD: u32 = 1 << 2;
pub(crate) const F_TR: u32 = 1 << 3;
pub(crate) const F_TD_TH: u32 = 1 << 4;
pub(crate) const F_TSECTION: u32 = 1 << 5;
pub(crate) const F_OPTION: u32 = 1 << 6;
pub(crate) const F_OPTGROUP: u32 = 1 << 7;
pub(crate) const F_HEADING: u32 = 1 << 8;
pub(crate) const F_VOID: u32 = 1 << 9;
pub(crate) const F_SPECIAL: u32 = 1 << 10;
pub(crate) const F_FOREIGN: u32 = 1 << 11;
pub(crate) const F_TCAP_COLG: u32 = 1 << 12;
pub(crate) const F_COL: u32 = 1 << 13;
pub(crate) const F_FORMAT: u32 = 1 << 14;
pub(crate) const F_MARKER: u32 = 1 << 15;
pub(crate) const F_RECONSTRUCT: u32 = 1 << 16;
pub(crate) const F_TABLE_CONTEXT: u32 = 1 << 17;
pub(crate) const F_SELECT: u32 = 1 << 18;
pub(crate) const F_P: u32 = 1 << 19;
pub(crate) const F_HEAD: u32 = 1 << 20;
pub(crate) const F_HEAD_CONTENT: u32 = 1 << 21;
pub(crate) const F_HEAD_TEXT: u32 = 1 << 22;
pub(crate) const F_IMAGE: u32 = 1 << 23;
pub(crate) const F_FRAME_TAG: u32 = 1 << 24;
pub(crate) const F_HTML_TAG: u32 = 1 << 25;
pub(crate) const F_BODY_OR_HTML: u32 = 1 << 26;
pub(crate) const F_STRIP_NL: u32 = 1 << 27;
pub(crate) const F_A_OR_NOBR: u32 = 1 << 28;
pub(crate) const F_TABLE_SCOPE: u32 = 1 << 29;
pub(crate) const F_SCOPE: u32 = 1 << 30;

pub(crate) const F_TRACKED: u32 =
    F_P | F_HEAD | F_FOREIGN | F_SELECT | F_TABLE_CONTEXT | F_MARKER;

impl TagId {
    pub const DOC: Self = Self(0);
    pub const TEXT: Self = Self(1);
    pub const UNKNOWN: Self = Self(2);

    // 3..=62: 60 high-frequency HTML tags with dedicated 1-to-1 bloom bits (`1u64 << id`).
    pub const DIV: Self = Self(3);
    pub const SPAN: Self = Self(4);
    pub const A: Self = Self(5);
    pub const P: Self = Self(6);
    pub const LI: Self = Self(7);
    pub const UL: Self = Self(8);
    pub const OL: Self = Self(9);
    pub const H1: Self = Self(10);
    pub const H2: Self = Self(11);
    pub const H3: Self = Self(12);
    pub const H4: Self = Self(13);
    pub const H5: Self = Self(14);
    pub const H6: Self = Self(15);
    pub const IMG: Self = Self(16);
    pub const BR: Self = Self(17);
    pub const HR: Self = Self(18);
    pub const TABLE: Self = Self(19);
    pub const THEAD: Self = Self(20);
    pub const TBODY: Self = Self(21);
    pub const TFOOT: Self = Self(22);
    pub const TR: Self = Self(23);
    pub const TD: Self = Self(24);
    pub const TH: Self = Self(25);
    pub const SCRIPT: Self = Self(26);
    pub const STYLE: Self = Self(27);
    pub const LINK: Self = Self(28);
    pub const META: Self = Self(29);
    pub const TITLE: Self = Self(30);
    pub const HEAD: Self = Self(31);
    pub const BODY: Self = Self(32);
    pub const HTML: Self = Self(33);
    pub const MAIN: Self = Self(34);
    pub const SECTION: Self = Self(35);
    pub const ARTICLE: Self = Self(36);
    pub const NAV: Self = Self(37);
    pub const HEADER: Self = Self(38);
    pub const FOOTER: Self = Self(39);
    pub const ASIDE: Self = Self(40);
    pub const FORM: Self = Self(41);
    pub const INPUT: Self = Self(42);
    pub const BUTTON: Self = Self(43);
    pub const SELECT: Self = Self(44);
    pub const OPTION: Self = Self(45);
    pub const OPTGROUP: Self = Self(46);
    pub const TEXTAREA: Self = Self(47);
    pub const LABEL: Self = Self(48);
    pub const PRE: Self = Self(49);
    pub const CODE: Self = Self(50);
    pub const EM: Self = Self(51);
    pub const STRONG: Self = Self(52);
    pub const B: Self = Self(53);
    pub const I: Self = Self(54);
    pub const U: Self = Self(55);
    pub const S: Self = Self(56);
    pub const SMALL: Self = Self(57);
    pub const FIGURE: Self = Self(58);
    pub const FIGCAPTION: Self = Self(59);
    pub const BLOCKQUOTE: Self = Self(60);
    pub const DL: Self = Self(61);
    pub const DT: Self = Self(62);

    // 63..NUM_TAGS: remaining HTML5 special/void/formatting tags (share bloom bit 63).
    pub const DD: Self = Self(63);
    pub const COL: Self = Self(64);
    pub const COLGROUP: Self = Self(65);
    pub const CAPTION: Self = Self(66);
    pub const SVG: Self = Self(67);
    pub const MATH: Self = Self(68);
    pub const TEMPLATE: Self = Self(69);
    pub const IFRAME: Self = Self(70);
    pub const NOSCRIPT: Self = Self(71);
    pub const NOFRAMES: Self = Self(72);
    pub const NOEMBED: Self = Self(73);
    pub const FRAMESET: Self = Self(74);
    pub const FRAME: Self = Self(75);
    pub const BASE: Self = Self(76);
    pub const BASEFONT: Self = Self(77);
    pub const BGSOUND: Self = Self(78);
    pub const AREA: Self = Self(79);
    pub const EMBED: Self = Self(80);
    pub const KEYGEN: Self = Self(81);
    pub const PARAM: Self = Self(82);
    pub const SOURCE: Self = Self(83);
    pub const TRACK: Self = Self(84);
    pub const WBR: Self = Self(85);
    pub const IMAGE: Self = Self(86);
    pub const APPLET: Self = Self(87);
    pub const MARQUEE: Self = Self(88);
    pub const OBJECT: Self = Self(89);
    pub const FIELDSET: Self = Self(90);
    pub const LEGEND: Self = Self(91);
    pub const DETAILS: Self = Self(92);
    pub const SUMMARY: Self = Self(93);
    pub const DIALOG: Self = Self(94);
    pub const ADDRESS: Self = Self(95);
    pub const CENTER: Self = Self(96);
    pub const DIR: Self = Self(97);
    pub const HGROUP: Self = Self(98);
    pub const LISTING: Self = Self(99);
    pub const MENU: Self = Self(100);
    pub const PLAINTEXT: Self = Self(101);
    pub const SEARCH: Self = Self(102);
    pub const XMP: Self = Self(103);
    pub const NOBR: Self = Self(104);
    pub const BIG: Self = Self(105);
    pub const FONT: Self = Self(106);
    pub const STRIKE: Self = Self(107);
    pub const TT: Self = Self(108);

    #[inline]
    pub const fn flags(self) -> u32 {
        TAG_FLAGS[self.0 as usize]
    }

    #[inline]
    pub const fn bloom_bit(self) -> u64 {
        match self.0 {
            0 | 1 => 0,
            2..=62 => 1u64 << self.0,
            _ => 1u64 << 63,
        }
    }

    /// True when `self.bloom_bit()` cannot collide with any other tag's bloom bit.
    #[inline]
    pub const fn has_exact_bloom_bit(self) -> bool {
        self.0 >= 3 && self.0 <= 62
    }

    #[inline]
    pub fn from_name(name: &str) -> Self {
        Self::from_bytes(name.as_bytes())
    }

    #[inline]
    pub fn from_bytes(b: &[u8]) -> Self {
        match b.len() {
            0 => Self::UNKNOWN,
            1 => match lo(b[0]) {
                b'a' => Self::A,
                b'b' => Self::B,
                b'i' => Self::I,
                b'p' => Self::P,
                b's' => Self::S,
                b'u' => Self::U,
                _ => Self::UNKNOWN,
            },
            2 => match pack2(b[0], b[1]) {
                P_BR => Self::BR,
                P_DD => Self::DD,
                P_DL => Self::DL,
                P_DT => Self::DT,
                P_EM => Self::EM,
                P_H1 => Self::H1,
                P_H2 => Self::H2,
                P_H3 => Self::H3,
                P_H4 => Self::H4,
                P_H5 => Self::H5,
                P_H6 => Self::H6,
                P_HR => Self::HR,
                P_LI => Self::LI,
                P_OL => Self::OL,
                P_TD => Self::TD,
                P_TH => Self::TH,
                P_TR => Self::TR,
                P_TT => Self::TT,
                P_UL => Self::UL,
                _ => Self::UNKNOWN,
            },
            3 => match pack3(b[0], b[1], b[2]) {
                P_BIG => Self::BIG,
                P_COL => Self::COL,
                P_DIR => Self::DIR,
                P_DIV => Self::DIV,
                P_IMG => Self::IMG,
                P_NAV => Self::NAV,
                P_PRE => Self::PRE,
                P_SVG => Self::SVG,
                P_WBR => Self::WBR,
                P_XMP => Self::XMP,
                _ => Self::UNKNOWN,
            },
            4 => match pack4(b[0], b[1], b[2], b[3]) {
                P_AREA => Self::AREA,
                P_BASE => Self::BASE,
                P_BODY => Self::BODY,
                P_CODE => Self::CODE,
                P_FONT => Self::FONT,
                P_FORM => Self::FORM,
                P_HEAD => Self::HEAD,
                P_HTML => Self::HTML,
                P_LINK => Self::LINK,
                P_MAIN => Self::MAIN,
                P_MATH => Self::MATH,
                P_MENU => Self::MENU,
                P_META => Self::META,
                P_NOBR => Self::NOBR,
                P_SPAN => Self::SPAN,
                _ => Self::UNKNOWN,
            },
            5..=8 => {
                let mut key = 0u64;
                let mut i = 0;
                while i < b.len() {
                    key |= (lo(b[i]) as u64) << (i * 8);
                    i += 1;
                }
                match key {
                    P_ASIDE => Self::ASIDE,
                    P_EMBED => Self::EMBED,
                    P_FRAME => Self::FRAME,
                    P_IMAGE => Self::IMAGE,
                    P_INPUT => Self::INPUT,
                    P_LABEL => Self::LABEL,
                    P_PARAM => Self::PARAM,
                    P_SMALL => Self::SMALL,
                    P_STYLE => Self::STYLE,
                    P_TABLE => Self::TABLE,
                    P_TBODY => Self::TBODY,
                    P_TFOOT => Self::TFOOT,
                    P_THEAD => Self::THEAD,
                    P_TITLE => Self::TITLE,
                    P_TRACK => Self::TRACK,
                    P_APPLET => Self::APPLET,
                    P_BUTTON => Self::BUTTON,
                    P_CENTER => Self::CENTER,
                    P_DIALOG => Self::DIALOG,
                    P_FIGURE => Self::FIGURE,
                    P_FOOTER => Self::FOOTER,
                    P_HEADER => Self::HEADER,
                    P_HGROUP => Self::HGROUP,
                    P_IFRAME => Self::IFRAME,
                    P_KEYGEN => Self::KEYGEN,
                    P_LEGEND => Self::LEGEND,
                    P_OBJECT => Self::OBJECT,
                    P_OPTION => Self::OPTION,
                    P_SCRIPT => Self::SCRIPT,
                    P_SEARCH => Self::SEARCH,
                    P_SELECT => Self::SELECT,
                    P_SOURCE => Self::SOURCE,
                    P_STRIKE => Self::STRIKE,
                    P_STRONG => Self::STRONG,
                    P_ADDRESS => Self::ADDRESS,
                    P_ARTICLE => Self::ARTICLE,
                    P_BGSOUND => Self::BGSOUND,
                    P_CAPTION => Self::CAPTION,
                    P_DETAILS => Self::DETAILS,
                    P_LISTING => Self::LISTING,
                    P_MARQUEE => Self::MARQUEE,
                    P_NOEMBED => Self::NOEMBED,
                    P_SECTION => Self::SECTION,
                    P_SUMMARY => Self::SUMMARY,
                    P_BASEFONT => Self::BASEFONT,
                    P_COLGROUP => Self::COLGROUP,
                    P_FIELDSET => Self::FIELDSET,
                    P_FRAMESET => Self::FRAMESET,
                    P_NOFRAMES => Self::NOFRAMES,
                    P_NOSCRIPT => Self::NOSCRIPT,
                    P_OPTGROUP => Self::OPTGROUP,
                    P_TEMPLATE => Self::TEMPLATE,
                    P_TEXTAREA => Self::TEXTAREA,
                    _ => Self::UNKNOWN,
                }
            }
            9 => {
                if b.eq_ignore_ascii_case(b"plaintext") {
                    Self::PLAINTEXT
                } else {
                    Self::UNKNOWN
                }
            }
            10 => match lo(b[0]) {
                b'f' if b.eq_ignore_ascii_case(b"figcaption") => Self::FIGCAPTION,
                b'b' if b.eq_ignore_ascii_case(b"blockquote") => Self::BLOCKQUOTE,
                _ => Self::UNKNOWN,
            },
            _ => Self::UNKNOWN,
        }
    }
}

pub(crate) const NUM_TAGS: usize = 109;

#[inline]
const fn lo(c: u8) -> u8 {
    if c.wrapping_sub(b'A') < 26 {
        c | 0x20
    } else {
        c
    }
}

#[inline]
const fn pack2(a: u8, b: u8) -> u16 {
    (lo(a) as u16) | ((lo(b) as u16) << 8)
}

#[inline]
const fn pack3(a: u8, b: u8, c: u8) -> u32 {
    (lo(a) as u32) | ((lo(b) as u32) << 8) | ((lo(c) as u32) << 16)
}

#[inline]
const fn pack4(a: u8, b: u8, c: u8, d: u8) -> u32 {
    (lo(a) as u32)
        | ((lo(b) as u32) << 8)
        | ((lo(c) as u32) << 16)
        | ((lo(d) as u32) << 24)
}

const fn pack8(s: &[u8]) -> u64 {
    let mut acc = 0u64;
    let mut i = 0;
    while i < s.len() {
        acc |= (s[i] as u64) << (i * 8);
        i += 1;
    }
    acc
}

const P_BR: u16 = pack2(b'b', b'r');
const P_DD: u16 = pack2(b'd', b'd');
const P_DL: u16 = pack2(b'd', b'l');
const P_DT: u16 = pack2(b'd', b't');
const P_EM: u16 = pack2(b'e', b'm');
const P_H1: u16 = pack2(b'h', b'1');
const P_H2: u16 = pack2(b'h', b'2');
const P_H3: u16 = pack2(b'h', b'3');
const P_H4: u16 = pack2(b'h', b'4');
const P_H5: u16 = pack2(b'h', b'5');
const P_H6: u16 = pack2(b'h', b'6');
const P_HR: u16 = pack2(b'h', b'r');
const P_LI: u16 = pack2(b'l', b'i');
const P_OL: u16 = pack2(b'o', b'l');
const P_TD: u16 = pack2(b't', b'd');
const P_TH: u16 = pack2(b't', b'h');
const P_TR: u16 = pack2(b't', b'r');
const P_TT: u16 = pack2(b't', b't');
const P_UL: u16 = pack2(b'u', b'l');

const P_BIG: u32 = pack3(b'b', b'i', b'g');
const P_COL: u32 = pack3(b'c', b'o', b'l');
const P_DIR: u32 = pack3(b'd', b'i', b'r');
const P_DIV: u32 = pack3(b'd', b'i', b'v');
const P_IMG: u32 = pack3(b'i', b'm', b'g');
const P_NAV: u32 = pack3(b'n', b'a', b'v');
const P_PRE: u32 = pack3(b'p', b'r', b'e');
const P_SVG: u32 = pack3(b's', b'v', b'g');
const P_WBR: u32 = pack3(b'w', b'b', b'r');
const P_XMP: u32 = pack3(b'x', b'm', b'p');

const P_AREA: u32 = pack4(b'a', b'r', b'e', b'a');
const P_BASE: u32 = pack4(b'b', b'a', b's', b'e');
const P_BODY: u32 = pack4(b'b', b'o', b'd', b'y');
const P_CODE: u32 = pack4(b'c', b'o', b'd', b'e');
const P_FONT: u32 = pack4(b'f', b'o', b'n', b't');
const P_FORM: u32 = pack4(b'f', b'o', b'r', b'm');
const P_HEAD: u32 = pack4(b'h', b'e', b'a', b'd');
const P_HTML: u32 = pack4(b'h', b't', b'm', b'l');
const P_LINK: u32 = pack4(b'l', b'i', b'n', b'k');
const P_MAIN: u32 = pack4(b'm', b'a', b'i', b'n');
const P_MATH: u32 = pack4(b'm', b'a', b't', b'h');
const P_MENU: u32 = pack4(b'm', b'e', b'n', b'u');
const P_META: u32 = pack4(b'm', b'e', b't', b'a');
const P_NOBR: u32 = pack4(b'n', b'o', b'b', b'r');
const P_SPAN: u32 = pack4(b's', b'p', b'a', b'n');

const P_ASIDE: u64 = pack8(b"aside");
const P_EMBED: u64 = pack8(b"embed");
const P_FRAME: u64 = pack8(b"frame");
const P_IMAGE: u64 = pack8(b"image");
const P_INPUT: u64 = pack8(b"input");
const P_LABEL: u64 = pack8(b"label");
const P_PARAM: u64 = pack8(b"param");
const P_SMALL: u64 = pack8(b"small");
const P_STYLE: u64 = pack8(b"style");
const P_TABLE: u64 = pack8(b"table");
const P_TBODY: u64 = pack8(b"tbody");
const P_TFOOT: u64 = pack8(b"tfoot");
const P_THEAD: u64 = pack8(b"thead");
const P_TITLE: u64 = pack8(b"title");
const P_TRACK: u64 = pack8(b"track");
const P_APPLET: u64 = pack8(b"applet");
const P_BUTTON: u64 = pack8(b"button");
const P_CENTER: u64 = pack8(b"center");
const P_DIALOG: u64 = pack8(b"dialog");
const P_FIGURE: u64 = pack8(b"figure");
const P_FOOTER: u64 = pack8(b"footer");
const P_HEADER: u64 = pack8(b"header");
const P_HGROUP: u64 = pack8(b"hgroup");
const P_IFRAME: u64 = pack8(b"iframe");
const P_KEYGEN: u64 = pack8(b"keygen");
const P_LEGEND: u64 = pack8(b"legend");
const P_OBJECT: u64 = pack8(b"object");
const P_OPTION: u64 = pack8(b"option");
const P_SCRIPT: u64 = pack8(b"script");
const P_SEARCH: u64 = pack8(b"search");
const P_SELECT: u64 = pack8(b"select");
const P_SOURCE: u64 = pack8(b"source");
const P_STRIKE: u64 = pack8(b"strike");
const P_STRONG: u64 = pack8(b"strong");
const P_ADDRESS: u64 = pack8(b"address");
const P_ARTICLE: u64 = pack8(b"article");
const P_BGSOUND: u64 = pack8(b"bgsound");
const P_CAPTION: u64 = pack8(b"caption");
const P_DETAILS: u64 = pack8(b"details");
const P_LISTING: u64 = pack8(b"listing");
const P_MARQUEE: u64 = pack8(b"marquee");
const P_NOEMBED: u64 = pack8(b"noembed");
const P_SECTION: u64 = pack8(b"section");
const P_SUMMARY: u64 = pack8(b"summary");
const P_BASEFONT: u64 = pack8(b"basefont");
const P_COLGROUP: u64 = pack8(b"colgroup");
const P_FIELDSET: u64 = pack8(b"fieldset");
const P_FRAMESET: u64 = pack8(b"frameset");
const P_NOFRAMES: u64 = pack8(b"noframes");
const P_NOSCRIPT: u64 = pack8(b"noscript");
const P_OPTGROUP: u64 = pack8(b"optgroup");
const P_TEMPLATE: u64 = pack8(b"template");
const P_TEXTAREA: u64 = pack8(b"textarea");

const fn build_tag_flags() -> [u32; NUM_TAGS] {
    let mut t = [F_RECONSTRUCT; NUM_TAGS];
    t[TagId::DOC.0 as usize] = 0;
    t[TagId::TEXT.0 as usize] = 0;
    t[TagId::UNKNOWN.0 as usize] = F_RECONSTRUCT;

    // dd, dt
    t[TagId::DD.0 as usize] = F_CLOSES_P | F_SPECIAL | F_DT_DD;
    t[TagId::DT.0 as usize] = F_CLOSES_P | F_SPECIAL | F_DT_DD;
    // li
    t[TagId::LI.0 as usize] = F_CLOSES_P | F_SPECIAL | F_LI;
    // h1..h6
    t[TagId::H1.0 as usize] = F_CLOSES_P | F_SPECIAL | F_HEADING;
    t[TagId::H2.0 as usize] = F_CLOSES_P | F_SPECIAL | F_HEADING;
    t[TagId::H3.0 as usize] = F_CLOSES_P | F_SPECIAL | F_HEADING;
    t[TagId::H4.0 as usize] = F_CLOSES_P | F_SPECIAL | F_HEADING;
    t[TagId::H5.0 as usize] = F_CLOSES_P | F_SPECIAL | F_HEADING;
    t[TagId::H6.0 as usize] = F_CLOSES_P | F_SPECIAL | F_HEADING;
    // hr
    t[TagId::HR.0 as usize] = F_CLOSES_P | F_SPECIAL | F_VOID;
    // table
    t[TagId::TABLE.0 as usize] =
        F_CLOSES_P | F_SPECIAL | F_MARKER | F_TABLE_CONTEXT | F_TABLE_SCOPE | F_SCOPE;
    // p
    t[TagId::P.0 as usize] = F_CLOSES_P | F_SPECIAL | F_P;
    // block elements closing <p>
    let blocks = [
        TagId::ADDRESS,
        TagId::ARTICLE,
        TagId::ASIDE,
        TagId::BLOCKQUOTE,
        TagId::CENTER,
        TagId::DETAILS,
        TagId::DIALOG,
        TagId::DIR,
        TagId::DIV,
        TagId::DL,
        TagId::FIELDSET,
        TagId::FIGCAPTION,
        TagId::FIGURE,
        TagId::FOOTER,
        TagId::FORM,
        TagId::HEADER,
        TagId::HGROUP,
        TagId::MAIN,
        TagId::MENU,
        TagId::NAV,
        TagId::OL,
        TagId::PLAINTEXT,
        TagId::SEARCH,
        TagId::SECTION,
        TagId::SUMMARY,
        TagId::UL,
        TagId::XMP,
    ];
    let mut i = 0;
    while i < blocks.len() {
        t[blocks[i].0 as usize] = F_CLOSES_P | F_SPECIAL;
        i += 1;
    }
    // pre, listing
    t[TagId::PRE.0 as usize] = F_CLOSES_P | F_SPECIAL | F_STRIP_NL;
    t[TagId::LISTING.0 as usize] = F_CLOSES_P | F_SPECIAL | F_STRIP_NL;
    // col
    t[TagId::COL.0 as usize] = F_VOID | F_SPECIAL | F_COL;
    // void + reconstruct
    let void_rec = [
        TagId::AREA,
        TagId::BR,
        TagId::EMBED,
        TagId::IMG,
        TagId::INPUT,
        TagId::KEYGEN,
        TagId::WBR,
    ];
    let mut i = 0;
    while i < void_rec.len() {
        t[void_rec[i].0 as usize] = F_VOID | F_SPECIAL | F_RECONSTRUCT;
        i += 1;
    }
    // image
    t[TagId::IMAGE.0 as usize] = F_VOID | F_SPECIAL | F_RECONSTRUCT | F_IMAGE;
    // void head content
    let void_head = [
        TagId::BASE,
        TagId::BASEFONT,
        TagId::BGSOUND,
        TagId::LINK,
        TagId::META,
    ];
    let mut i = 0;
    while i < void_head.len() {
        t[void_head[i].0 as usize] = F_VOID | F_SPECIAL | F_HEAD_CONTENT;
        i += 1;
    }
    // param, source, track
    t[TagId::PARAM.0 as usize] = F_VOID | F_SPECIAL;
    t[TagId::SOURCE.0 as usize] = F_VOID | F_SPECIAL;
    t[TagId::TRACK.0 as usize] = F_VOID | F_SPECIAL;
    // frame
    t[TagId::FRAME.0 as usize] = F_VOID | F_SPECIAL | F_FRAME_TAG;
    // table parts
    t[TagId::TR.0 as usize] = F_SPECIAL | F_TR | F_TABLE_CONTEXT;
    t[TagId::TD.0 as usize] = F_SPECIAL | F_TD_TH | F_MARKER | F_SCOPE;
    t[TagId::TH.0 as usize] = F_SPECIAL | F_TD_TH | F_MARKER | F_SCOPE;
    t[TagId::THEAD.0 as usize] = F_SPECIAL | F_TSECTION | F_TABLE_CONTEXT;
    t[TagId::TBODY.0 as usize] = F_SPECIAL | F_TSECTION | F_TABLE_CONTEXT;
    t[TagId::TFOOT.0 as usize] = F_SPECIAL | F_TSECTION | F_TABLE_CONTEXT;
    t[TagId::CAPTION.0 as usize] = F_SPECIAL | F_TCAP_COLG | F_MARKER | F_SCOPE;
    t[TagId::COLGROUP.0 as usize] = F_SPECIAL | F_TCAP_COLG | F_TABLE_CONTEXT;
    // select parts
    t[TagId::OPTION.0 as usize] = F_OPTION | F_RECONSTRUCT;
    t[TagId::OPTGROUP.0 as usize] = F_OPTGROUP | F_RECONSTRUCT;
    // foreign
    t[TagId::SVG.0 as usize] = F_FOREIGN | F_RECONSTRUCT;
    t[TagId::MATH.0 as usize] = F_FOREIGN | F_RECONSTRUCT;
    // applet, marquee, object
    t[TagId::APPLET.0 as usize] = F_SPECIAL | F_MARKER | F_RECONSTRUCT | F_SCOPE;
    t[TagId::MARQUEE.0 as usize] = F_SPECIAL | F_MARKER | F_RECONSTRUCT | F_SCOPE;
    t[TagId::OBJECT.0 as usize] = F_SPECIAL | F_MARKER | F_RECONSTRUCT | F_SCOPE;
    // template
    t[TagId::TEMPLATE.0 as usize] =
        F_SPECIAL | F_MARKER | F_HEAD_CONTENT | F_TABLE_SCOPE | F_SCOPE;
    // button, select
    t[TagId::BUTTON.0 as usize] = F_SPECIAL | F_RECONSTRUCT;
    t[TagId::SELECT.0 as usize] = F_SPECIAL | F_RECONSTRUCT | F_SELECT;
    // head, html, body, frameset
    t[TagId::HEAD.0 as usize] = F_SPECIAL | F_HEAD | F_HEAD_CONTENT;
    t[TagId::HTML.0 as usize] =
        F_SPECIAL | F_HEAD_CONTENT | F_HTML_TAG | F_BODY_OR_HTML | F_TABLE_SCOPE | F_SCOPE;
    t[TagId::BODY.0 as usize] = F_SPECIAL | F_BODY_OR_HTML;
    t[TagId::FRAMESET.0 as usize] = F_SPECIAL | F_FRAME_TAG;
    // head raw/text
    let head_txt = [
        TagId::NOFRAMES,
        TagId::NOSCRIPT,
        TagId::SCRIPT,
        TagId::STYLE,
        TagId::TITLE,
    ];
    let mut i = 0;
    while i < head_txt.len() {
        t[head_txt[i].0 as usize] = F_SPECIAL | F_HEAD_CONTENT | F_HEAD_TEXT;
        i += 1;
    }
    // textarea, iframe, noembed
    t[TagId::TEXTAREA.0 as usize] = F_SPECIAL | F_STRIP_NL;
    t[TagId::IFRAME.0 as usize] = F_SPECIAL;
    t[TagId::NOEMBED.0 as usize] = F_SPECIAL;
    // formatting
    t[TagId::A.0 as usize] = F_FORMAT | F_RECONSTRUCT | F_A_OR_NOBR;
    t[TagId::NOBR.0 as usize] = F_FORMAT | F_RECONSTRUCT | F_A_OR_NOBR;
    let fmt = [
        TagId::B,
        TagId::BIG,
        TagId::CODE,
        TagId::EM,
        TagId::FONT,
        TagId::I,
        TagId::S,
        TagId::SMALL,
        TagId::STRIKE,
        TagId::STRONG,
        TagId::TT,
        TagId::U,
    ];
    let mut i = 0;
    while i < fmt.len() {
        t[fmt[i].0 as usize] = F_FORMAT | F_RECONSTRUCT;
        i += 1;
    }
    t
}

pub(crate) static TAG_FLAGS: [u32; NUM_TAGS] = build_tag_flags();

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tag_lookup_case_insensitive_and_control_safe() {
        assert_eq!(TagId::from_name("div"), TagId::DIV);
        assert_eq!(TagId::from_name("DIV"), TagId::DIV);
        assert_eq!(TagId::from_name("FigCaption"), TagId::FIGCAPTION);
        assert_eq!(TagId::from_name("BLOCKQUOTE"), TagId::BLOCKQUOTE);
        assert_eq!(TagId::from_name("PlainText"), TagId::PLAINTEXT);
        assert_eq!(TagId::from_name("h\x11"), TagId::UNKNOWN);
        assert_eq!(TagId::from_name("custom-elem"), TagId::UNKNOWN);
        assert_eq!(TagId::from_name("svg:rect"), TagId::UNKNOWN);
    }
}
