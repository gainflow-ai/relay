use super::*;
use html5ever::tokenizer::Tag;
use std::collections::HashSet;
fn attr<'a>(tag: &'a Tag, key: &str) -> &'a str {
    tag.attrs
        .iter()
        .find(|a| a.name.local.as_ref() == key)
        .map(|a| a.value.as_ref())
        .unwrap_or_default()
}
#[derive(Default)]
pub struct Blocks {
    labels: Vec<String>,
    meta: Vec<String>,
    title: Option<String>,
    titles: Vec<String>,
    semantic: Vec<String>,
    records: Vec<String>,
    capture: Option<String>,
    flight: Option<String>,
    flight_total: usize,
    size: usize,
}
fn safe(s: &str) -> bool {
    !s.is_empty() && s.len() < 1200 && !s.contains("://") && !s.contains('<') && !s.contains('@')
}
impl Blocks {
    pub fn begin_title(&mut self) {
        if self.titles.len() < 2 {
            self.title = Some(String::new())
        }
    }
    pub fn end_title(&mut self) {
        if let Some(t) = self.title.take() {
            let v = compact(&t);
            if safe(&v) && v.split_whitespace().count() > 1 {
                self.titles.push(v)
            }
        }
    }
    pub fn start(&mut self, tag: &Tag) {
        if self.size < 2_000_000
            && (matches!(
                attr(tag, "type"),
                "application/ld+json" | "application/json"
            ) || attr(tag, "id") == "__NEXT_DATA__")
        {
            self.capture = Some(String::new())
        } else if attr(tag, "src").is_empty()
            && self.flight_total < 1250000
            && self.records.len() < 280
        {
            self.flight = Some(String::new());
        }
    }
    pub fn script_text(&mut self, t: &str) {
        if let Some(s) = self.title.as_mut() {
            if s.len() + t.len() < 1024 {
                s.push_str(t)
            }
            return;
        }
        if let Some(buf) = self.flight.as_mut() {
            let prefix = "self.__next_f.push(";
            if buf.len() + t.len() > 384000 || self.flight_total + t.len() > 1250000 {
                self.flight = None;
            } else {
                buf.push_str(t);
                let current = buf.trim_start();
                if !(current.starts_with(prefix) || prefix.starts_with(current)) {
                    self.flight = None;
                } else {
                    self.flight_total += t.len()
                }
            }
        }
        if let Some(s) = self.capture.as_mut() {
            self.size += t.len();
            if self.size > 2_000_000 {
                self.capture = None
            } else {
                s.push_str(t)
            }
        }
    }
    pub fn finish(&mut self) {
        if let Some(chunk) = self.flight.take() {
            let payload = chunk.trim().trim_end_matches(';').trim_end();
            if let Some(inner) = payload
                .strip_prefix("self.__next_f.push(")
                .and_then(|s| s.strip_suffix(')'))
            {
                if let Ok((1, parts)) = serde_json::from_str::<(u8, String)>(inner) {
                    for line in parts.lines().take(360) {
                        let Some((id, raw)) = line.split_once(':') else {
                            continue;
                        };
                        if !id.bytes().all(|v| v.is_ascii_hexdigit())
                            || !(raw.starts_with('[') || raw.starts_with('{'))
                        {
                            continue;
                        }
                        if let Ok(tree) = serde_json::from_str::<Value>(raw) {
                            self.react(&tree, 0)
                        }
                    }
                }
            }
        }
        if let Some(s) = self.capture.take() {
            if let Ok(v) = serde_json::from_str::<Value>(&s) {
                self.visit(&v, 0)
            }
        }
    }
    fn react(&mut self, v: &Value, d: u8) {
        if d > 22 || self.records.len() >= 280 {
            return;
        }
        if let Some(a) = v.as_array() {
            if a.first().and_then(Value::as_str) == Some("$") {
                let Some(props) = a.get(3).and_then(Value::as_object) else {
                    return;
                };
                let tag = a.get(1).and_then(Value::as_str).unwrap_or_default();
                if matches!(tag, "script" | "style" | "template" | "input" | "noscript")
                    || props.contains_key("hidden")
                    || props
                        .get("aria-hidden")
                        .is_some_and(|v| v == true || v == "true")
                {
                    return;
                }
                if tag.as_bytes().first().is_some_and(u8::is_ascii_lowercase) {
                    for key in ["aria-label", "placeholder", "children"] {
                        if let Some(Value::String(t)) = props.get(key) {
                            if safe(t)
                                && !t.starts_with('$')
                                && t.trim().len() > 1
                                && !t.contains('␞')
                            {
                                self.records.push(compact(t));
                            }
                        }
                    }
                }
                if let Some(child) = props.get("children") {
                    self.react(child, d + 1)
                }
            } else {
                for e in a.iter().take(128) {
                    self.react(e, d + 1)
                }
            }
        } else if let Some(child) = v.get("children") {
            self.react(child, d + 1)
        }
    }
    fn visit(&mut self, v: &Value, d: u8) {
        if d > 16 || self.records.len() >= 320 {
            return;
        }
        match v {
            Value::Object(map) => {
                let mut fields = Vec::new();
                for key in [
                    "name",
                    "title",
                    "headline",
                    "description",
                    "text",
                    "caption",
                    "label",
                    "brand",
                    "model",
                    "tickerSymbol",
                    "sku",
                    "price",
                    "priceCurrency",
                    "availability",
                    "datePublished",
                    "version",
                    "value",
                    "unitText",
                    "productName",
                    "displayName",
                    "priceText",
                    "planName",
                    "amount",
                    "currency",
                    "billingPeriod",
                    "lowPrice",
                    "highPrice",
                    "buttonText",
                    "subtitle",
                    "summary",
                    "heading",
                    "shortDescription",
                    "ariaLabel",
                    "softwareVersion",
                    "releaseDate",
                    "applicationCategory",
                    "openingHours",
                    "unitCode",
                    "featureList",
                ] {
                    if let Some(t) = map.get(key) {
                        let s = match t {
                            Value::String(x) if safe(x) => compact(x),
                            Value::Number(x) => x.to_string(),
                            _ => continue,
                        };
                        fields.push(format!("{} {}", key, s));
                    }
                }
                for key in [
                    "author",
                    "creator",
                    "publisher",
                    "brand",
                    "manufacturer",
                    "offers",
                    "priceSpecification",
                ] {
                    if let Some(Value::Object(child)) = map.get(key) {
                        let mut parts = Vec::new();
                        for k in [
                            "name",
                            "price",
                            "priceCurrency",
                            "unitText",
                            "billingDuration",
                        ] {
                            match child.get(k) {
                                Some(Value::String(x)) if safe(x) => parts.push(compact(x)),
                                Some(Value::Number(n)) => parts.push(n.to_string()),
                                _ => {}
                            }
                        }
                        if !parts.is_empty() {
                            fields.push(format!("{} {}", key, parts.join(" ")))
                        }
                    }
                }
                if !fields.is_empty() {
                    self.records.push(fields.join(" | "))
                }
                for (k, c) in map {
                    if matches!(
                        k.as_str(),
                        "user"
                            | "viewer"
                            | "session"
                            | "account"
                            | "auth"
                            | "profile"
                            | "tracking"
                            | "config"
                            | "cookies"
                            | "authorization"
                            | "credentials"
                    ) {
                        continue;
                    }
                    if c.is_array() || c.is_object() {
                        self.visit(c, d + 1)
                    }
                }
            }
            Value::Array(a) => {
                for c in a.iter().take(256) {
                    self.visit(c, d + 1)
                }
            }
            _ => {}
        }
    }
    pub fn meta(&mut self, t: &Tag) {
        let v = attr(t, "content");
        let prop = attr(t, "property");
        if self.semantic.len() < 30
            && safe(v)
            && matches!(
                prop,
                "product:price:amount"
                    | "product:price:currency"
                    | "product:availability"
                    | "product:brand"
                    | "article:author"
                    | "og:site_name"
                    | "og:book:author"
            )
        {
            self.semantic.push(format!("{} {}", prop, v));
        }
        let name = attr(t, "name");
        if self.semantic.len() < 30
            && safe(v)
            && matches!(
                name,
                "application-name"
                    | "author"
                    | "twitter:label1"
                    | "twitter:label2"
                    | "twitter:data1"
                    | "twitter:data2"
            )
        {
            self.semantic.push(format!("{} {}", name, v));
        }
        if self.meta.len() < 8
            && matches!(
                (attr(t, "property"), attr(t, "name")),
                ("og:title" | "og:description", _)
                    | (_, "description" | "twitter:title" | "twitter:description")
            )
        {
            let v = attr(t, "content");
            if safe(v) {
                self.meta.push(compact(v))
            }
        }
    }
    pub fn label(&mut self, t: &Tag) {
        if self.labels.len() >= 240
            || attr(t, "aria-hidden") == "true"
            || t.attrs.iter().any(|a| a.name.local.as_ref() == "hidden")
            || attr(t, "type") == "hidden"
            || attr(t, "style")
                .to_ascii_lowercase()
                .replace(' ', "")
                .contains("display:none")
        {
            return;
        }
        if matches!(
            t.name.as_ref(),
            "button"
                | "img"
                | "textarea"
                | "input"
                | "select"
                | "a"
                | "option"
                | "abbr"
                | "summary"
                | "time"
        ) {
            for key in [
                "title",
                "placeholder",
                "aria-description",
                "aria-valuetext",
                "datetime",
            ] {
                let s = attr(t, key);
                if safe(s) && s.len() < 256 {
                    self.labels.push(compact(s))
                }
            }
            if t.name.as_ref() == "input"
                && matches!(attr(t, "type"), "button" | "submit" | "reset")
            {
                let s = attr(t, "value");
                if safe(s) {
                    self.labels.push(compact(s))
                }
            }
        }
        if self.records.len() < 240 {
            for key in ["data-props", "data-page", "data-product", "data-state"] {
                let s = attr(t, key);
                if s.starts_with('{') && s.len() + self.size < 2_000_000 {
                    self.size += s.len();
                    if let Ok(v) = serde_json::from_str::<Value>(s) {
                        self.visit(&v, 0)
                    }
                }
            }
        }
        if matches!(t.name.as_ref(), "button" | "copy-button" | "code" | "pre") {
            for key in [
                "data-clipboard-text",
                "data-code",
                "data-copy",
                "data-command",
            ] {
                let s = attr(t, key);
                if safe(s) && s.len() < 600 && !s.contains('␞') {
                    self.labels.push(compact(s));
                }
            }
        }
        let key = match t.name.as_ref() {
            "img" => "alt",
            "a" | "button" | "input" | "select" | "textarea" | "div" | "span" | "section"
            | "nav" | "svg" => "aria-label",
            _ if !attr(t, "role").is_empty() || t.name.as_ref().contains('-') => "aria-label",
            _ => return,
        };
        let val = attr(t, key);
        if safe(val) && val.len() < 256 {
            self.labels.push(compact(val))
        }
    }
    pub fn append(&self, s: &mut String) -> (usize, usize) {
        let mut seen = HashSet::new();
        let mut n = [0usize; 5];
        for (i, arr) in [
            &self.titles,
            &self.meta,
            &self.semantic,
            &self.labels,
            &self.records,
        ]
        .iter()
        .enumerate()
        {
            for val in arr.iter() {
                if seen.insert(val) && !val.is_empty() {
                    if !s.is_empty() {
                        s.push_str(" ␞ ")
                    }
                    s.push_str(val);
                    n[i] += 1
                }
            }
        }
        (n[4], n[3])
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn hydration() {
        let x=extract(br#"<html><head><meta property="og:title" content="Gear"><script type="application/ld+json">{"name":"Sneaker","offers":{"price":24,"priceCurrency":"USD"}}</script></head><body><button aria-label="Add">+</button><script>alert('hidden')</script></body></html>"#).0;
        assert!(
            x.contains("Gear")
                && x.contains("name Sneaker")
                && x.contains("price 24")
                && x.contains("Add")
                && !x.contains("hidden"),
            "{x}"
        );
    }
    #[test]
    fn fragments() {
        let (tx, rx) = tokio::sync::mpsc::channel(16);
        for chunk in "<p>Żółw</p><p><span>4</span><span>USD</span></p>"
            .as_bytes()
            .chunks(4)
        {
            tx.try_send(chunk.to_vec()).unwrap()
        }
        drop(tx);
        assert_eq!(stream(rx, encoding_rs::UTF_8).0, "Żółw 4 USD");
    }
    #[test]
    fn head_and_labels() {
        let (s,_)=extract(br#"<head><title>Bank &amp; Trust</title><meta property="product:price:amount" content="19.50"></head><body><input type="submit" value="Try now"><input type="password" value="do not include"><input hidden placeholder="private content"><button title="Open this image"></button></body>"#);
        assert!(
            s.contains("Bank & Trust")
                && s.contains("Try now")
                && s.contains("Open this image")
                && s.contains("19.50"),
            "{}",
            s
        );
        assert!(!s.contains("private") && !s.contains("do not include"));
    }
    #[test]
    fn contextual_fields() {
        let (s,_)=extract(br#"<head><script type="application/ld+json">{"name":"Sample A","offers":{"price":9,"priceCurrency":"USD"}}</script></head><body><div data-props='{&quot;planName&quot;:&quot;Gold Tier&quot;}'></div></body>"#);
        assert!(
            s.contains("name Sample A | offers 9 USD") && s.contains("planName Gold Tier"),
            "{}",
            s
        );
    }
}

#[cfg(test)]
mod r5 {
    use super::*;
    #[test]
    fn hydration_text() {
        let flight=serde_json::json!([1,"1:[\"$\",\"button\",null,{\"children\":\"Add files\",\"user\":{\"name\":\"do not return\"}}]"]);
        let source =
            format!("<head><script>self.__next_f.push({flight});</script></head><body></body>");
        let t = extract(source.as_bytes()).0;
        assert!(
            t.contains("Add files") && !t.contains("do not return"),
            "{t}"
        );
    }
    #[test]
    fn commands() {
        let a=extract(br#"<copy-button data-clipboard-text="brew install package"></copy-button><x-tool role="button" aria-label="Start now"></x-tool>"#).0;
        assert!(a.contains("brew install package") && a.contains("Start now"));
    }
}
