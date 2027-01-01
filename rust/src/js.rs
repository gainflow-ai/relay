use super::*;
use rquickjs::{context::EvalOptions, Context, Runtime};
use std::collections::{BTreeMap, HashSet};
use std::io::Read;
use std::process::{Command, Stdio};

const SOURCE_CAP: usize = 2_000_000;
const EXTERNAL_CAP: usize = 850_000;
const TIME_MS: u64 = 135;
#[derive(Default, Serialize, Deserialize)]
pub struct Report {
    pub attempted: bool,
    pub scripts: usize,
    pub ok: usize,
    pub errors: usize,
    pub timeout: bool,
    pub ms: u64,
    pub initial_bytes: usize,
    pub dom_end: usize,
    pub added_dom: usize,
    pub added_state: usize,
    pub external: Vec<Asset>,
    pub failed: bool,
}
#[derive(Default, Serialize, Deserialize)]
pub struct Asset {
    path: String,
    status: u16,
    bytes: usize,
    ms: u64,
    accepted: bool,
}
#[derive(Default, Serialize, Deserialize)]
struct Output {
    dom: Vec<String>,
    state: Vec<String>,
}
#[derive(Default, Serialize, Deserialize)]
struct Outcome {
    ok: usize,
    errors: usize,
    timeout: bool,
    data: Output,
}
#[derive(Default, Serialize)]
struct Document {
    nodes: Vec<(usize, String, BTreeMap<String, String>, String)>,
    #[serde(skip)]
    stack: Vec<(String, usize)>,
    #[serde(skip)]
    script: Option<String>,
    #[serde(skip)]
    active: bool,
    #[serde(skip)]
    size: usize,
    #[serde(skip)]
    scripts: Vec<(bool, String)>,
}
#[derive(Default)]
struct Capture(RefCell<Document>);
impl TokenSink for Capture {
    type Handle = ();
    fn process_token(&self, t: Token, _: u64) -> TokenSinkResult<()> {
        let mut d = self.0.borrow_mut();
        let parent = d.stack.last().map(|x| x.1).unwrap_or_default();
        match t {
            Token::TagToken(tag) => {
                let name = tag.name.as_ref();
                if tag.kind != StartTag {
                    if name == "script" {
                        if let Some(s) = d.script.take() {
                            if d.active && !s.trim().is_empty() {
                                d.scripts.push((false, s))
                            }
                        }
                    }
                    if let Some(p) = d.stack.iter().rposition(|(n, _)| n == name) {
                        d.stack.truncate(p)
                    }
                } else if name == "script" {
                    let field = |k: &str| {
                        tag.attrs
                            .iter()
                            .find(|x| x.name.local.as_ref() == k)
                            .map(|a| a.value.as_ref())
                            .unwrap_or("")
                    };
                    let ty = field("type").to_ascii_lowercase();
                    d.active = (ty.is_empty() || ty.contains("javascript") || ty == "module")
                        && d.scripts.len() < 100;
                    let source = field("src");
                    if d.active && !source.is_empty() {
                        d.scripts.push((true, source.into()));
                        d.active = false
                    }
                    d.script = Some(String::new());
                    return TokenSinkResult::RawData(RawKind::ScriptData);
                } else if name == "style" || name == "iframe" || name == "noscript" {
                    return TokenSinkResult::RawData(RawKind::Rawtext);
                } else if d.nodes.len() < 6400 && d.stack.len() < 88 && d.size < SOURCE_CAP {
                    let mut attrs = BTreeMap::new();
                    for a in tag.attrs.iter().take(24) {
                        let key = a.name.local.as_ref();
                        if a.value.len() < 1024
                            && (matches!(
                                key,
                                "id" | "class"
                                    | "role"
                                    | "name"
                                    | "value"
                                    | "type"
                                    | "aria-label"
                                    | "aria-hidden"
                                    | "hidden"
                                    | "style"
                                    | "alt"
                                    | "title"
                            ) || key.starts_with("data-"))
                        {
                            attrs.insert(key.into(), a.value.to_string());
                            d.size += a.value.len();
                        }
                    }
                    d.nodes.push((parent, name.into(), attrs, String::new()));
                    let i = d.nodes.len();
                    if !tag.self_closing
                        && !matches!(
                            name,
                            "meta"
                                | "link"
                                | "br"
                                | "img"
                                | "input"
                                | "hr"
                                | "area"
                                | "base"
                                | "source"
                                | "track"
                                | "col"
                                | "embed"
                                | "wbr"
                                | "param"
                        )
                    {
                        d.stack.push((name.into(), i))
                    }
                    if matches!(name, "title" | "textarea") {
                        return TokenSinkResult::RawData(RawKind::Rcdata);
                    }
                }
            }
            Token::CharacterTokens(t) => {
                if d.script.is_some() {
                    if d.active && d.size + t.len() <= SOURCE_CAP {
                        d.size += t.len();
                        d.script.as_mut().unwrap().push_str(&t)
                    } else {
                        d.active = false
                    }
                } else if !t.trim().is_empty()
                    && d.nodes.len() < 6400
                    && d.size + t.len() < SOURCE_CAP
                    && parent != 0
                {
                    d.size += t.len();
                    if let Some((p, k, _, s)) = d.nodes.last_mut() {
                        if *p == parent && k.is_empty() {
                            s.push_str(&t);
                            return TokenSinkResult::Continue;
                        }
                    }
                    d.nodes
                        .push((parent, String::new(), BTreeMap::new(), t.to_string()))
                }
            }
            _ => {}
        }
        TokenSinkResult::Continue
    }
}
fn capture(html: String) -> Document {
    let parser = Tokenizer::new(Capture::default(), Default::default());
    let queue = BufferQueue::default();
    queue.push_back(html.into());
    let _ = parser.feed(&queue);
    parser.end();
    parser.sink.0.into_inner()
}
fn run(seed: String, scripts: Vec<String>) -> Result<Outcome, rquickjs::Error> {
    let rt = Runtime::new()?;
    rt.set_memory_limit(20 << 20);
    rt.set_max_stack_size(512 << 10);
    let start = Instant::now();
    let expired = move || start.elapsed() >= Duration::from_millis(TIME_MS);
    rt.set_interrupt_handler(Some(Box::new(expired)));
    let ctx = Context::full(&rt)?;
    ctx.with(|c| {
        let mut out = Outcome::default();
        c.globals().set("__input", seed)?;
        c.eval::<(), _>(include_str!("dom.js"))?;
        for script in scripts {
            if expired() {
                break;
            }
            let mut opts = EvalOptions::default();
            opts.strict = false;
            match c.eval_with_options::<(), _>(script, opts) {
                Ok(()) => out.ok += 1,
                Err(_) => {
                    let _ = c.catch();
                    out.errors += 1
                }
            }
            for _ in 0..12 {
                if expired() || !c.execute_pending_job() {
                    break;
                }
            }
        }
        for call in ["__ready()", "__tick()", "__tick()"] {
            if expired() {
                break;
            }
            if c.eval::<(), _>(call).is_err() {
                let _ = c.catch();
                out.errors += 1
            }
            for _ in 0..32 {
                if expired() || !c.execute_pending_job() {
                    break;
                }
            }
        }
        if !expired() {
            let raw = c.eval::<String, _>("__collect()")?;
            out.data = serde_json::from_str(&raw).unwrap_or_default();
        }
        out.timeout = expired();
        Ok(out)
    })
}
// Fresh process, no inherited environment or page-callable Rust bindings.
// On macOS lock down files, processes and network before parsing input.
pub fn worker() -> Result<(), Box<dyn std::error::Error>> {
    #[cfg(target_os = "macos")]
    {
        use std::ffi::{c_char, c_int};
        #[link(name = "sandbox")]
        unsafe extern "C" {
            fn sandbox_init(profile: *const c_char, flags: u64, error: *mut *mut c_char) -> c_int;
        }
        let rc = unsafe {
            sandbox_init(
                c"(version 1)(deny default)(allow sysctl-read)".as_ptr(),
                0,
                std::ptr::null_mut(),
            )
        };
        if rc != 0 {
            return Err("sandbox init failed".into());
        }
    }
    let (seed, scripts): (String, Vec<String>) =
        serde_json::from_reader(std::io::stdin().lock().take(16 << 20))?;
    let result = run(seed, scripts)?;
    serde_json::to_writer(std::io::stdout().lock(), &result)?;
    Ok(())
}
fn isolate(seed: String, scripts: Vec<String>) -> Option<Outcome> {
    let mut child = Command::new(std::env::current_exe().ok()?)
        .arg("js-worker")
        .env_clear()
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;

    let (tx, rx) = std::sync::mpsc::channel::<()>();
    // The process remains owned until wait; no kill by recycled PID.
    let mut input = child.stdin.take()?;
    let output = child.stdout.take()?;
    let watcher = std::thread::spawn(move || {
        if rx.recv_timeout(Duration::from_millis(570)).is_err() {
            let _ = child.kill();
        }
        child.wait().ok()
    });
    let write = serde_json::to_writer(&mut input, &(seed, scripts));
    drop(input);
    let data = serde_json::from_reader(output.take(1 << 20)).ok();
    let _ = tx.send(());

    if watcher.join().ok()??.success() && write.is_ok() {
        data
    } else {
        None
    }
}
fn excluded(s: &str) -> bool {
    let s = s.to_ascii_lowercase();
    [
        "googletagmanager",
        "google-analytics",
        "analytics.js",
        "doubleclick",
        "turnstile",
        "captcha",
        "challenge-platform",
        "/cdn-cgi/",
        "hotjar",
        "facebook.net",
        "sentry.io",
        "datadome",
        "botmanager",
    ]
    .iter()
    .any(|k| s.contains(k))
}
fn asset_url(url: &Url, src: &str) -> Option<Url> {
    let u = url.join(src).ok()?;
    (u.scheme() == "https"
        && allowed(&u)
        && u.origin() == url.origin()
        && u.path().ends_with(".js")
        && !excluded(src))
    .then_some(u)
}
async fn load(c: &Client, url: Url) -> (Asset, Option<String>) {
    let now = Instant::now();
    let mut a = Asset {
        path: format!("{}{}", url.origin().ascii_serialization(), url.path()),
        ..Default::default()
    };
    let content = async {
        let mut r = c
            .get(url)
            .timeout(Duration::from_millis(850))
            .send()
            .await
            .ok()?;
        a.status = r.status().as_u16();
        if a.status != 200 || r.content_length().unwrap_or(0) > EXTERNAL_CAP as u64 {
            return None;
        }
        if !r
            .headers()
            .get("content-type")
            .and_then(|v| v.to_str().ok())
            .unwrap_or("")
            .contains("javascript")
        {
            return None;
        }
        let mut buf = Vec::new();
        while let Some(b) = r.chunk().await.ok()? {
            a.bytes += b.len();
            if a.bytes > EXTERNAL_CAP {
                return None;
            }
            buf.extend_from_slice(&b)
        }
        String::from_utf8(buf).ok()
    }
    .await;
    a.ms = now.elapsed().as_millis() as u64;
    a.accepted = content.is_some();
    (a, content)
}
pub fn client() -> Client {
    Client::builder()
        .no_proxy()
        .dns_resolver(Arc::new(PublicDns))
        .user_agent("RelayReader/0.5 (+https://github.com/gainflow-ai/relay)")
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .expect("TLS unavailable")
}
fn state_marker(s: &str) -> bool {
    [
        "__next_f",
        "__INITIAL_STATE__",
        "__PRELOADED_STATE__",
        "__NUXT__",
        "__APOLLO_STATE__",
        "ytInitialData",
        "__NEXT_DATA__",
        "document.write(",
        ".innerHTML",
        ".textContent",
    ]
    .iter()
    .any(|k| s.contains(k))
}
pub async fn extend(c: Client, gate: Arc<Semaphore>, url: Url, html: String, p: &mut Page) {
    p.js.initial_bytes = p.text.len();
    p.js.dom_end = p.text.len();
    let thin = p.text.len() < 1100 || !p.reason.is_empty();
    if html.is_empty() || (!thin && !state_marker(&html)) {
        return;
    }
    let t = Instant::now();
    let Ok(mut doc) = tokio::task::spawn_blocking(move || capture(html)).await else {
        p.js.failed = true;
        return;
    };
    let seed=json!({"nodes": &doc.nodes,"url":{"href":url.as_str(),"host":url.host_str(),"hostname":url.host_str(),"origin":url.origin().ascii_serialization(),"protocol":format!("{}:",url.scheme()),"pathname":url.path(),"search":url.query().map(|s|format!("?{s}")).unwrap_or_default()}}).to_string();
    drop(doc.nodes);
    let mut scripts = Vec::new();
    let mut pending = JoinSet::new();
    let mut bytes = 0;
    for (i, (ext, s)) in doc.scripts.drain(..).enumerate() {
        if ext {
            if thin && pending.len() < 2 {
                if let Some(u) = asset_url(&url, &s) {
                    let c = c.clone();
                    pending.spawn(async move { (i, load(&c, u).await) });
                }
            }
        } else if !s.trim().is_empty()
            && s.len() + bytes < SOURCE_CAP
            && (thin || state_marker(&s))
            && !excluded(&s)
        {
            bytes += s.len();
            scripts.push((i, s))
        }
    }
    while let Some(Ok((i, (a, s)))) = pending.join_next().await {
        p.js.external.push(a);
        if let Some(source) = s {
            scripts.push((i, source))
        }
    }
    if !scripts.is_empty() {
        scripts.sort_by_key(|x| x.0);
        p.js.attempted = true;
        p.js.scripts = scripts.len();
        let _permit = gate.acquire().await.unwrap();
        let result = tokio::task::spawn_blocking(move || {
            isolate(seed, scripts.into_iter().map(|x| x.1).collect())
        })
        .await;
        if let Ok(Some(out)) = result {
            p.js.ok = out.ok;
            p.js.errors = out.errors;
            p.js.timeout = out.timeout;
            let mut unique = HashSet::new();
            for (i, items) in [out.data.dom, out.data.state].into_iter().enumerate() {
                for s in items {
                    let s = compact(&s);
                    if s.len() < 2
                        || s.contains('␞')
                        || p.text.len() + s.len() > 220000
                        || !unique.insert(s.clone())
                        || p.text.contains(&s)
                    {
                        continue;
                    }
                    if !p.text.is_empty() {
                        p.text.push_str(" ␞ ")
                    }
                    p.text.push_str(&s);
                    if i == 0 {
                        p.js.added_dom += 1
                    } else {
                        p.js.added_state += 1
                    }
                }
                if i == 0 {
                    p.js.dom_end = p.text.len()
                }
            }
            if p.text.len() > p.js.initial_bytes {
                p.route = "rust+js".into();
                p.selected = p.route.clone();
                p.reason = reason(&p.text, p.bytes, 1)
            }
        } else {
            p.js.failed = true
        }
    }
    p.js.ms = t.elapsed().as_millis() as u64;
}
#[cfg(test)]
mod tests {
    use super::*;
    fn demo(src: &str) -> Outcome {
        let doc=capture(format!("<html><body><div id='root' data-cost='17'><b class='cost'>Zero</b></div><script>{src}</script></body></html>"));
        run(
            json!({"nodes":doc.nodes,"url":{}}).to_string(),
            vec![doc.scripts[0].1.clone()],
        )
        .unwrap()
    }
    #[test]
    fn dom() {
        let o=demo("document.addEventListener('DOMContentLoaded',()=>{document.querySelector('#root .cost').textContent='Price '+document.getElementById('root').dataset.cost})");
        assert_eq!(o.data.dom, ["Price 17"])
    }
    #[test]
    fn insertion() {
        let o=demo("let e=document.createElement('span');document.body.appendChild(e);e.innerHTML='<i>new &amp; ready</i>';setTimeout(()=>{e.append('now')},0)");
        assert_eq!(o.data.dom, ["new & ready now"])
    }
    #[test]
    fn async_jobs() {
        let o =
            demo("Promise.resolve().then(()=>document.querySelector('b').textContent='Resolved');");
        assert_eq!(o.data.dom, ["Resolved"])
    }
    #[test]
    fn loop_exit() {
        assert!(demo("while(true){}").timeout)
    }
    #[test]
    fn hidden() {
        assert!(demo("document.write('<div hidden>hidden</div>')")
            .data
            .dom
            .is_empty())
    }
    #[test]
    fn isolation() {
        let o=demo("document.write([typeof process,typeof fetch,typeof require,typeof std,typeof os].join(' '))");
        assert_eq!(
            o.data.dom,
            ["undefined undefined undefined undefined undefined"]
        )
    }
    #[test]
    fn state() {
        let o=demo("self.__INITIAL_STATE__={title:'Sale',auth:{label:'private'}}; self.__next_f=[[1,'4:{\"children\":\"Store\"}']]");
        assert_eq!(o.data.state, ["Sale", "Store"])
    }
    #[test]
    fn origin() {
        let u = Url::parse("https://example.org/a").unwrap();
        assert!(asset_url(&u, "/app.js").is_some());
        for bad in [
            "//evil.org/app.js",
            "http://example.org/file.js",
            "/captcha.js",
            "file:///tmp/x.js",
            "/get?x=.js",
        ] {
            assert!(asset_url(&u, bad).is_none())
        }
    }
}
