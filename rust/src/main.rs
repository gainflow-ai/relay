// Local text reader for trusted public URLs. Each input and output is one JSON line.
use html5ever::tokenizer::{
    states::RawKind, BufferQueue, StartTag, Token, TokenSink, TokenSinkResult, Tokenizer,
};

use reqwest::{
    dns::{Addrs, Name, Resolve, Resolving},
    Client, Url,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use std::time::{SystemTime, UNIX_EPOCH};
mod data;
mod js;

use std::{
    cell::RefCell,
    io::Write,
    net::IpAddr,
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::{sync::Semaphore, task::JoinSet};

const MAX_BYTES: usize = 8 << 20;
#[derive(Deserialize)]
struct Job {
    id: u64,
    url: String,
}
#[derive(Serialize, Default)]
struct Page {
    id: u64,
    status: u16,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    paths: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    moved: Option<String>,
    bytes: usize,
    ms: u64,
    text: String,
    #[serde(rename = "cause")]
    reason: &'static str,
    route: String,
    selected: String,
    at: u64,
    #[serde(rename = "httpMS")]
    local_ms: u64,
    #[serde(rename = "firstStatus")]
    initial: u16,
    structured: usize,
    labels: usize,
    parse_us: u64,
    js: js::Report,
    #[serde(skip)]
    follow: Option<Url>,
    meta_followed: bool,
    #[serde(default)]
    media: String,
    #[serde(default)]
    headers_ms: u64,
    #[serde(default)]
    network_error: String,
    #[serde(default)]
    attempts: u8,
    #[serde(default)]
    meta_status: u16,
}
fn public(ip: IpAddr) -> bool {
    match ip.to_canonical() {
        IpAddr::V4(v) => {
            let [a, b, c, _] = v.octets();
            !(v.is_private()
                || v.is_loopback()
                || v.is_link_local()
                || v.is_documentation()
                || a == 0
                || a >= 224
                || a == 100 && (64..128).contains(&b)
                || a == 198 && (b == 18 || b == 19)
                || a == 192 && b == 0 && c == 0)
        }
        IpAddr::V6(v) => {
            let s = v.segments();
            (0x2000..0x4000).contains(&s[0])
                && s[0] != 0x2002
                && !(s[0] == 0x2001 && (s[1] == 0xdb8 || s[1] < 0x200))
        }
    }
}
struct PublicDns;
impl Resolve for PublicDns {
    fn resolve(&self, name: Name) -> Resolving {
        Box::pin(async move {
            let ips: Vec<_> = tokio::net::lookup_host((name.as_str(), 0))
                .await?
                .filter(|a| public(a.ip()))
                .collect();
            if ips.is_empty() {
                return Err(std::io::Error::other("no public address").into());
            }
            Ok(Box::new(ips.into_iter()) as Addrs)
        })
    }
}
fn allowed(u: &Url) -> bool {
    if u.scheme() != "https"
        || u.query().is_some()
        || !u.username().is_empty()
        || u.password().is_some()
        || !matches!(u.port_or_known_default(), Some(443))
    {
        return false;
    }
    let Some(host) = u.host_str() else {
        return false;
    };
    host.trim_matches(['[', ']'])
        .parse::<IpAddr>()
        .map(public)
        .unwrap_or(!host.eq_ignore_ascii_case("localhost"))
}
fn www_move(from: &Url, to: &Url) -> bool {
    let a = from.host_str().unwrap_or_default();
    let b = to.host_str().unwrap_or_default();
    allowed(to)
        && to.scheme() == "https"
        && to.query().is_none()
        && to.fragment().is_none()
        && (a.strip_prefix("www.") == Some(b) || b.strip_prefix("www.") == Some(a))
}

fn client() -> Client {
    Client::builder()
        .no_proxy()
        .dns_resolver(Arc::new(PublicDns))
        .gzip(true)
        .brotli(true)
        .user_agent("RelayReader/0.5 (+https://github.com/gainflow-ai/relay)")
        .connect_timeout(Duration::from_millis(2350))
        .timeout(Duration::from_millis(5250))
        .redirect(reqwest::redirect::Policy::custom(|a| {
            if a.previous().len() >= 7
                || !allowed(a.url())
                || !a
                    .previous()
                    .first()
                    .is_some_and(|u| u.origin() == a.url().origin())
            {
                // Return only an observable www/apex move. Never follow it here.
                if a.previous().len() < 7
                    && a.previous().first().is_some_and(|u| www_move(u, a.url()))
                {
                    a.stop()
                } else {
                    a.error("invalid redirect")
                }
            } else {
                a.follow()
            }
        }))
        .build()
        .expect("TLS unavailable")
}

#[derive(Default)]
struct Visible {
    out: String,
    start_main: Option<usize>,
    error_links: Option<Vec<String>>,
    refresh: Option<String>,
    skip: Option<(String, u32)>,
    scripts: usize,
    data: data::Blocks,
}
#[derive(Default)]
struct Sink(RefCell<Visible>);
impl TokenSink for Sink {
    type Handle = ();
    fn process_token(&self, t: Token, _: u64) -> TokenSinkResult<()> {
        let mut v = self.0.borrow_mut();
        match t {
            Token::CharacterTokens(text) if v.skip.is_none() && v.out.len() < 500000 => {
                v.out.push_str(&text)
            }
            Token::CharacterTokens(text) => v.data.script_text(&text),
            Token::TagToken(tag) => {
                let n = tag.name.as_ref();
                let start = tag.kind == StartTag;
                if start
                    && matches!(
                        n,
                        "body" | "main" | "article" | "section" | "h1" | "div" | "p"
                    )
                    && v.skip.as_ref().is_some_and(|(k, _)| k == "head")
                {
                    v.skip = None;
                }
                if start && n == "a" && v.skip.is_none() {
                    if let Some(paths) = v.error_links.as_mut() {
                        if paths.len() < 180 {
                            if let Some(href) =
                                tag.attrs.iter().find(|a| a.name.local.as_ref() == "href")
                            {
                                let path = href.value.as_ref();
                                if path.starts_with('/')
                                    && !path.starts_with("//")
                                    && path.len() <= 300
                                    && path
                                        .bytes()
                                        .all(|b| b.is_ascii_alphanumeric() || b"/._~-".contains(&b))
                                {
                                    paths.push(path.to_owned());
                                }
                            }
                        }
                    }
                }
                let active = v.skip.as_ref().map(|(k, _)| k == "head").unwrap_or(true);
                if n == "title" && v.skip.as_ref().is_some_and(|x| x.0 == "head") {
                    if start {
                        v.data.begin_title()
                    } else {
                        v.data.end_title()
                    }
                }
                if n == "script" {
                    if start && active {
                        v.data.start(&tag)
                    }
                    if !start {
                        v.data.finish()
                    }
                }
                if start && active && n == "meta" {
                    if v.refresh.is_none() && v.skip.as_ref().is_some_and(|x| x.0 == "head") {
                        let field = |key: &str| {
                            tag.attrs
                                .iter()
                                .find(|a| a.name.local.as_ref() == key)
                                .map(|a| a.value.as_ref())
                        };
                        if field("http-equiv")
                            .is_some_and(|x| x.trim().eq_ignore_ascii_case("refresh"))
                        {
                            v.refresh = field("content").and_then(refresh_path)
                        }
                    }
                    v.data.meta(&tag)
                }
                if start && v.skip.is_none() {
                    v.data.label(&tag)
                }
                if let Some((name, nest)) = v.skip.as_mut() {
                    if name == n {
                        if !start {
                            *nest -= 1;
                            if *nest == 0 {
                                v.skip = None
                            }
                        } else if !tag.self_closing {
                            *nest += 1;
                        }
                    }
                } else {
                    if matches!(
                        n,
                        "html"
                            | "body"
                            | "div"
                            | "section"
                            | "nav"
                            | "article"
                            | "p"
                            | "main"
                            | "h1"
                            | "h2"
                            | "h3"
                            | "h4"
                            | "h5"
                            | "li"
                            | "pre"
                            | "ul"
                            | "ol"
                            | "table"
                            | "td"
                            | "tr"
                            | "br"
                            | "footer"
                            | "header"
                            | "aside"
                            | "summary"
                            | "label"
                            | "dd"
                            | "dt"
                            | "dl"
                            | "button"
                            | "form"
                            | "hr"
                            | "th"
                            | "address"
                            | "blockquote"
                            | "figure"
                            | "h6"
                            | "figcaption"
                            | "option"
                            | "caption"
                            | "code"
                            | "details"
                    ) && !v.out.ends_with(' ')
                    {
                        v.out.push(' ')
                    }
                    if start
                        && !tag.self_closing
                        && !matches!(
                            n,
                            "br" | "img"
                                | "link"
                                | "meta"
                                | "input"
                                | "hr"
                                | "source"
                                | "area"
                                | "base"
                                | "col"
                                | "embed"
                                | "param"
                                | "track"
                                | "wbr"
                        )
                    {
                        if n == "script" {
                            v.scripts += 1
                        }
                        let shadow = n == "template"
                            && tag.attrs.iter().any(|a| {
                                a.name.local.as_ref() == "shadowrootmode"
                                    && a.value.as_ref() == "open"
                            });
                        if (!shadow
                            && matches!(
                                n,
                                "head"
                                    | "style"
                                    | "script"
                                    | "noscript"
                                    | "template"
                                    | "svg"
                                    | "canvas"
                                    | "iframe"
                                    | "dialog"
                            ))
                            || tag.attrs.iter().any(|a| match a.name.local.as_ref() {
                                "hidden" => true,
                                "style" => {
                                    let style = a.value.to_ascii_lowercase().replace(' ', "");
                                    style.contains("display:none")
                                        || style.contains("visibility:hidden")
                                }
                                _ => false,
                            })
                        {
                            v.skip = Some((n.to_owned(), 1));
                        }
                    }
                }
                if start
                    && !tag.self_closing
                    && v.skip.is_none()
                    && v.start_main.is_none()
                    && (n == "main"
                        || tag
                            .attrs
                            .iter()
                            .any(|a| a.name.local.as_ref() == "role" && a.value.as_ref() == "main"))
                {
                    v.start_main = Some(v.out.len());
                }
                if matches!(
                    n,
                    "span" | "strong" | "em" | "a" | "b" | "small" | "sup" | "time"
                ) && v.skip.is_none()
                    && !v.out.ends_with(' ')
                {
                    v.out.push(' ');
                }
                if start && !tag.self_closing {
                    match n {
                        "script" => return TokenSinkResult::RawData(RawKind::ScriptData),
                        "style" | "iframe" => return TokenSinkResult::RawData(RawKind::Rawtext),
                        "textarea" | "title" => return TokenSinkResult::RawData(RawKind::Rcdata),
                        _ => {}
                    }
                }
            }
            _ => {}
        }
        TokenSinkResult::Continue
    }
}

#[cfg(test)]
fn extract(bytes: &[u8]) -> (String, usize) {
    let (tx, rx) = tokio::sync::mpsc::channel(2);
    tx.try_send(bytes.to_vec()).unwrap();
    drop(tx);
    let (txt, _, count, _, _, _) = stream(rx, encoding_rs::UTF_8);
    (txt, count)
}
fn stream(
    mut rx: tokio::sync::mpsc::Receiver<Vec<u8>>,
    enc: &'static encoding_rs::Encoding,
) -> (String, u64, usize, usize, usize, Option<String>) {
    let parser = Tokenizer::new(Sink::default(), Default::default());
    let queue = BufferQueue::default();
    let mut decoder = enc.new_decoder();
    let mut decode = String::new();
    let mut micros = 0;
    loop {
        let next = rx.blocking_recv();
        let end = next.is_none();
        let bytes = next.unwrap_or_default();
        let now = Instant::now();
        decode.clear();
        decode.reserve(
            decoder
                .max_utf8_buffer_length(bytes.len())
                .unwrap_or(bytes.len() * 4 + 12),
        );
        let (_, n, _) = decoder.decode_to_string(&bytes, &mut decode, end);
        debug_assert_eq!(n, bytes.len());
        if !decode.is_empty() {
            queue.push_back(decode.as_str().into());
            let _ = parser.feed(&queue);
        }
        micros += now.elapsed().as_micros() as u64;
        if end {
            break;
        }
    }
    let now = Instant::now();
    parser.end();
    let v = parser.sink.0.borrow();
    let mut text = compact(&v.out);
    // Reserve room for evidence outside a large body instead of losing it on truncation.
    if text.len() > 145000 {
        if let Some(mark) = v.start_main {
            let main = compact(&v.out[mark..]);
            if main.len() > 90 {
                text = main;
                let mut nav = compact(&v.out[..mark]);
                if !nav.is_empty() && text.len() < 140000 {
                    cap(&mut nav, 145000 - text.len() - 6);
                    text.push_str(" ␞ ");
                    text.push_str(&nav);
                }
            }
        }
    }
    if text.len() > 145000 {
        // Keep the tail (frequently reference tables and limitations), but keep quotes disjoint.
        let mut last = text.len() - 22500;
        while !text.is_char_boundary(last) {
            last += 1;
        }
        let suffix = text[last..].to_string();
        cap(&mut text, 122490);
        text.push_str(" ␞ ");
        text.push_str(&suffix)
    }
    let (structured, labels) = v.data.append(&mut text);
    (
        text,
        micros + now.elapsed().as_micros() as u64,
        v.scripts,
        structured,
        labels,
        v.refresh.clone(),
    )
}
// An error page is navigation only. Its text must never enter a document.
fn paths_from_error(bytes: &[u8]) -> Vec<String> {
    let sink = Sink::default();
    sink.0.borrow_mut().error_links = Some(Vec::new());
    let tok = Tokenizer::new(sink, Default::default());
    let queue = BufferQueue::default();
    queue.push_back(String::from_utf8_lossy(bytes).as_ref().into());
    let _ = tok.feed(&queue);
    tok.end();
    tok.sink.0.into_inner().error_links.unwrap_or_default()
}

fn compact(s: &str) -> String {
    let mut out = String::with_capacity(s.len().min(250000));
    for w in s.split_whitespace() {
        if !out.is_empty() {
            out.push(' ')
        }
        out.push_str(w);
        if out.len() > 800000 {
            break;
        }
    }
    out
}
fn cap(t: &mut String, n: usize) {
    if let Some((off, _)) = t.char_indices().nth(n) {
        t.truncate(off)
    }
}
fn reason(s: &str, n: usize, scripts: usize) -> &'static str {
    if s.len() < 90 {
        return "empty";
    }
    let top = s
        .chars()
        .take(1100)
        .collect::<String>()
        .to_ascii_lowercase();
    if [
        "just a moment",
        "access denied",
        "verify you are human",
        "checking your browser",
        "please turn javascript on",
        "unusual traffic",
    ]
    .iter()
    .any(|needle| top.contains(needle))
    {
        return "interstitial";
    }
    if s.len() < 3500
        && [
            "enable javascript to",
            "enable javascript in",
            "javascript is disabled",
        ]
        .iter()
        .any(|needle| top.contains(needle))
    {
        return "thin";
    }
    if scripts > 0 && (s.len() < 750 || (s.len() < 2500 && n > s.len() * 115)) {
        return "thin";
    }
    ""
}
fn text_document(raw: &str) -> String {
    // Preserve literal code examples and type parameters. No HTML tokenizer here.
    let mut s = compact(raw);
    cap(&mut s, 180000);
    s
}
fn refresh_path(s: &str) -> Option<String> {
    let (delay, url) = s.split_once(';')?;
    if delay.trim() != "0" {
        return None;
    }
    let (k, p) = url.trim().split_once('=')?;
    let p = p.trim().trim_matches(|c| c == '\'' || c == '"');
    if !k.trim().eq_ignore_ascii_case("url")
        || p.is_empty()
        || p.len() > 1024
        || p.contains(['?', '#', '@', '\\'])
        || p.chars().any(|c| c.is_control())
    {
        return None;
    }
    Some(p.to_owned())
}
fn same_site(base: &Url, s: &str) -> Option<Url> {
    let dest = base.join(s).ok()?;
    (dest.scheme() == "https"
        && allowed(&dest)
        && dest.origin() == base.origin()
        && dest.query().is_none()
        && dest.fragment().is_none()
        && &dest != base)
        .then_some(dest)
}
async fn fetch(c: &Client, job: &Job, renderer: Option<(Client, Arc<Semaphore>)>) -> Page {
    let now = Instant::now();
    let mut p = fetch_once(c, job, renderer.clone()).await;
    if let Some(dest) = p.follow.take() {
        let next = Job {
            id: job.id,
            url: dest.to_string(),
        };
        let remaining = Duration::from_millis(5250).saturating_sub(now.elapsed());
        let client = js::client();
        p.attempts = 2;
        if let Ok(mut q) =
            tokio::time::timeout(remaining, fetch_once(&client, &next, renderer)).await
        {
            p.meta_status = q.status;
            if q.status == 200 && q.text.len() > p.text.len() && q.follow.is_none() {
                q.meta_followed = true;
                q.attempts = 2;
                q.meta_status = q.status;
                q.bytes += p.bytes;
                q.parse_us += p.parse_us;
                return q;
            }
        }
    }
    p
}
async fn fetch_once(c: &Client, job: &Job, renderer: Option<(Client, Arc<Semaphore>)>) -> Page {
    let mut p = Page {
        id: job.id,
        route: "rust".into(),
        selected: "rust".into(),
        reason: "url",
        ..Page::default()
    };
    let Ok(url) = Url::parse(&job.url) else {
        return p;
    };
    if !allowed(&url) {
        return p;
    }
    p.reason = "network";
    p.attempts = 1;
    let sent = Instant::now();
    let result = c
        .get(url)
        .header(
            "Accept",
            "text/markdown, text/html;q=0.98, application/xhtml+xml;q=0.95, text/plain;q=0.8",
        )
        .header("Accept-Language", "en-US,en;q=0.8")
        .send()
        .await;
    p.headers_ms = sent.elapsed().as_millis() as u64;
    let mut response = match result {
        Ok(response) => response,
        Err(e) => {
            p.network_error = if e.is_timeout() {
                "timeout"
            } else if e.is_connect() {
                "connect"
            } else if e.is_redirect() {
                "redirect"
            } else {
                "transport"
            }
            .into();
            return p;
        }
    };
    p.status = response.status().as_u16();
    if matches!(p.status, 301 | 302 | 303 | 307 | 308) {
        p.moved = response
            .headers()
            .get("location")
            .and_then(|v| v.to_str().ok())
            .and_then(|s| response.url().join(s).ok())
            .filter(|to| www_move(response.url(), to))
            .map(|to| to.to_string());
        p.reason = "redirect";
        return p;
    }
    if p.status >= 400 {
        if matches!(p.status, 404 | 410)
            && response
                .headers()
                .get("content-type")
                .and_then(|h| h.to_str().ok())
                .is_some_and(|h| h.starts_with("text/html"))
        {
            let mut raw = Vec::new();
            const LIMIT: usize = 160 * 1024;
            while raw.len() < LIMIT {
                let Ok(Some(chunk)) = response.chunk().await else {
                    break;
                };
                raw.extend_from_slice(&chunk[..chunk.len().min(LIMIT - raw.len())]);
            }
            p.bytes = raw.len();
            p.paths = paths_from_error(&raw);
        }
        p.reason = "status";
        return p;
    }

    p.media = response
        .headers()
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .unwrap_or_default()
        .split(';')
        .next()
        .unwrap_or_default()
        .trim()
        .to_ascii_lowercase();
    let enc = response
        .headers()
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.split_once("charset="))
        .and_then(|(_, v)| encoding_rs::Encoding::for_label(v.trim_matches('"').as_bytes()))
        .unwrap_or(encoding_rs::UTF_8);
    if matches!(
        p.media.as_str(),
        "text/plain" | "text/markdown" | "text/x-markdown"
    ) {
        let mut bytes = Vec::new();
        let limit = 512 * 1024;
        while bytes.len() < limit {
            match response.chunk().await {
                Ok(Some(block)) => {
                    bytes.extend_from_slice(&block[..block.len().min(limit - bytes.len())])
                }
                Ok(None) => break,
                Err(_) => {
                    p.network_error = "body".into();
                    break;
                }
            }
        }
        let start = Instant::now();
        p.bytes = bytes.len();
        let raw = enc.decode(&bytes).0;
        p.text = text_document(&raw);
        p.reason = if p.bytes >= limit {
            "truncated"
        } else {
            reason(&p.text, p.bytes, 0)
        };
        if p.reason == "interstitial" {
            p.text.clear();
        }
        p.route = "rust-text".into();
        p.js.initial_bytes = p.text.len();
        p.js.dom_end = p.text.len();
        p.parse_us = start.elapsed().as_micros() as u64;
        return p;
    }
    let (tx, rx) = tokio::sync::mpsc::channel(4);
    let parser = tokio::task::spawn_blocking(move || stream(rx, enc));
    let mut complete = true;
    let mut html = Vec::new();
    let final_url = response.url().clone();
    loop {
        match response.chunk().await {
            Ok(Some(data)) => {
                let take = data.len().min(MAX_BYTES - p.bytes);
                p.bytes += take;
                if renderer.is_some() && html.len() < 2_500_000 {
                    html.extend_from_slice(&data[..take.min(2_500_000 - html.len())])
                }
                if tx.send(data[..take].to_vec()).await.is_err() || p.bytes >= MAX_BYTES {
                    complete = false;
                    break;
                }
            }
            Ok(None) => break,
            Err(_) => {
                complete = false;
                break;
            }
        }
    }
    drop(tx);
    let Ok((mut text, cost, scripts, n, labels, refresh)) = parser.await else {
        p.reason = "parser";
        return p;
    };
    p.structured = n;
    p.labels = labels;
    p.parse_us = cost;
    cap(&mut text, 180000);
    p.reason = if complete {
        reason(&text, p.bytes, scripts)
    } else {
        "truncated"
    };
    if p.reason != "interstitial" {
        p.text = text;
    }
    if p.status == 200 && complete && p.reason != "interstitial" && p.text.len() < 1024 {
        p.follow = refresh.and_then(|ref s| same_site(&final_url, s));
        if p.follow.is_some() {
            return p;
        }
    }
    p.js.initial_bytes = p.text.len();
    p.js.dom_end = p.text.len();
    if let Some((c, g)) = renderer {
        if (scripts > 0 || html.windows(7).any(|s| s.eq_ignore_ascii_case(b"<script")))
            && p.status == 200
            && complete
            && p.reason != "interstitial"
        {
            let source = enc.decode(&html).0.into_owned();
            drop(html);
            js::extend(c, g, final_url, source, &mut p).await;
        }
    }
    p
}
fn epoch() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_millis() as u64
}
fn main() -> Result<(), Box<dyn std::error::Error>> {
    if std::env::args().nth(1).as_deref() == Some("js-worker") {
        return js::worker();
    }
    dispatcher()
}
#[tokio::main(flavor = "multi_thread", worker_threads = 4)]
async fn dispatcher() -> Result<(), Box<dyn std::error::Error>> {
    let path = std::env::args()
        .nth(1)
        .ok_or("Pass a trusted list of public URLs in JSON")?;
    let list: Vec<Job> = serde_json::from_slice(&std::fs::read(path)?)?;
    let mut ids = std::collections::HashSet::new();
    for j in &list {
        if !ids.insert(j.id) || !Url::parse(&j.url).is_ok_and(|u| allowed(&u)) {
            return Err("duplicate ID or unsupported URL".into());
        }
    }
    let limit = std::env::var("JOBS")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(8usize)
        .clamp(1, 32);
    let sem = Arc::new(Semaphore::new(limit));
    let client = client();
    let renderer = match std::env::args().nth(2).as_deref() {
        Some("js") => Some((js::client(), Arc::new(Semaphore::new(2)))),
        None | Some("static") => None,
        _ => return Err("Use static or js".into()),
    };
    let mut tasks = JoinSet::new();
    for j in list {
        let guard = sem.clone().acquire_owned().await?;
        let c = client.clone();
        let extra = renderer.clone();
        tasks.spawn(async move {
            let _guard = guard;
            let st = Instant::now();
            let mut p = fetch(&c, &j, extra).await;
            p.initial = p.status;
            p.local_ms = st.elapsed().as_millis() as u64;

            p.local_ms = p.local_ms.saturating_sub(p.js.ms);
            p.ms = st.elapsed().as_millis() as u64;
            let mut out = std::io::stdout().lock();
            p.at = epoch();
            serde_json::to_writer(&mut out, &p).unwrap();
            writeln!(out).unwrap();
        });
        while let Some(r) = tasks.try_join_next() {
            r?
        }
    }
    while let Some(r) = tasks.join_next().await {
        r?
    }
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn text() {
        assert_eq!(extract(b"<head><title>no</title></head><body><p>First &amp; second</p><div hidden><div>wrong</div></div><script> if (a < b) foo()</script><div><b>free</b> trial</div></body>"),("First & second free trial".into(),1));
    }
    #[test]
    fn network() {
        for s in [
            "https://127.0.0.1/",
            "https://example.org/?q=abc",
            "http://example.org/",
            "http://[::1]/",
            "http://169.254.169.254/",
            "https://10.2.3.4/",
            "file:///tmp/x",
            "http://[::ffff:127.0.0.1]",
            "http://example.org:8080/",
        ] {
            assert!(!allowed(&Url::parse(s).unwrap()))
        }
        assert!(allowed(&Url::parse("https://example.org/").unwrap()));
    }
    #[test]
    fn decisions() {
        assert_eq!(reason("abc", 8, 0), "empty");
        assert_eq!(reason(&"a".repeat(900), 3000, 1), "");
        assert_eq!(
            reason(&"just a moment ".repeat(20), 3000, 1),
            "interstitial"
        );
    }
    #[test]
    fn hidden() {
        assert_eq!(
            extract("<p>żółw</p><p style='display: none'>invisible</p><p>日本</p>".as_bytes()).0,
            "żółw 日本"
        );
    }
}

#[cfg(test)]
mod reader_regression {
    use super::*;
    #[test]
    fn main_is_readable() {
        let html = format!(
            "<nav>{}</nav><main>{}</main>",
            "nav ".repeat(60000),
            "required evidence ".repeat(12)
        );
        assert!(extract(html.as_bytes()).0.starts_with("required evidence"));
    }
    #[test]
    fn blocked_links() {
        let base = Url::parse("https://docs.example.org/page").unwrap();
        for s in [
            "https://example.org/a",
            "//evil.org/",
            "http://docs.example.org/b",
            "/page",
            concat!("https://u@", "docs.example.org/test"),
            "/b?q",
            "/p#f",
            "file:///tmp",
        ] {
            assert!(same_site(&base, s).is_none())
        }
        for s in ["10;url=next", "0;url=/#foo", "0;url=?key=1", "0;url="] {
            assert!(refresh_path(s).is_none())
        }
    }
    #[test]
    fn parse_refresh() {
        let (tx, rx) = tokio::sync::mpsc::channel(2);
        tx.try_send(
            br#"<head><meta content="0; URL='next.html'" http-equiv="Refresh"></head>"#.to_vec(),
        )
        .unwrap();
        drop(tx);
        let r = stream(rx, encoding_rs::UTF_8).5.unwrap();
        assert_eq!(r, "next.html");
        let base = Url::parse("https://docs.example.org/home").unwrap();
        assert_eq!(
            same_site(&base, &r).unwrap().as_str(),
            "https://docs.example.org/next.html"
        );
    }
}

#[cfg(test)]
mod native_r5_tests {
    use super::*;
    #[test]
    fn implied_body() {
        assert!(
            extract(b"<head><title>Quick guide</title><body>important text")
                .0
                .contains("important text")
        )
    }
    #[test]
    fn open_shadow() {
        let s=extract(br#"<template>unmounted</template><template shadowrootmode="open"><span>pay now</span></template>"#).0;
        assert!(s.contains("pay now") && !s.contains("unmounted"));
    }
    #[test]
    fn literals() {
        assert!(text_document("Install   tool <name>  & check").contains("tool <name> & check"))
    }
    #[test]
    fn late() {
        let s = extract(
            format!(
                "<main>Start {} End of reference</main>",
                "line ".repeat(31000)
            )
            .as_bytes(),
        )
        .0;
        assert!(s.starts_with("Start") && s.contains("␞") && s.ends_with("End of reference"));
    }
}

#[cfg(test)]
mod address_tests {
    use super::*;
    #[test]
    fn only_observed_paths() {
        let html=br#"<script>var x='<a href="/bad">';</script><a href="/docs/one">link</a><a href="//other.org/path"><a href="/?token=drop"><a href="/path%2fother"><a href="https://other.org/test">"#;
        assert_eq!(paths_from_error(html), vec!["/docs/one"]);
        assert_eq!(
            paths_from_error(&b"<a href='/one'>link</a>".repeat(300)).len(),
            180
        );
    }
    #[test]
    fn narrow_host_moves() {
        let u = Url::parse("https://example.org/a").unwrap();
        assert!(www_move(
            &u,
            &Url::parse("https://www.example.org/doc").unwrap()
        ));
        for dest in [
            "https://other.example.org",
            "https://www.example.org/a?a=1",
            "http://www.example.org/",
            "https://www.example.org.other.example/",
        ] {
            assert!(!www_move(&u, &Url::parse(dest).unwrap()));
        }
    }
}
