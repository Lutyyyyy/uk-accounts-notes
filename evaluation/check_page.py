"""Build a self-contained, keyboard-friendly page for checking extracted notes."""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import html
import json
import mimetypes
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.config import load_config
from pipeline.extract import iter_results
from pipeline.ingest.ocr import load_pages
from pipeline.model import to_dict
from pipeline.structure import find_marks


DEFAULT_OPTIONS = [
    {"key": "1", "code": "correct", "label": "Everything correct", "exclusive": True},
    {"key": "2", "code": "amount_wrong", "label": "Wrong figure"},
    {"key": "3", "code": "amount_missing", "label": "Figure or row missing"},
    {"key": "4", "code": "name_wrong", "label": "Wrong row or column name"},
    {"key": "5", "code": "text_wrong", "label": "Text wrong or missing"},
    {"key": "6", "code": "heading_wrong", "label": "Heading or boundaries wrong"},
    {"key": "7", "code": "added", "label": "Added, not on the page"},
    {"key": "8", "code": "heading_row", "label": "Only a heading row missing"},
    {"key": "0", "code": "unsure", "label": "Can't tell", "exclusive": True},
]


def _read_items(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data.get("items"), list) or not data.get("name"):
        raise ValueError("items file needs non-empty 'name' and an 'items' list")
    options = data.get("options", DEFAULT_OPTIONS)
    ids = [str(x.get("id", "")) for x in data["items"]]
    keys = [str(x.get("key", "")) for x in options]
    codes = [str(x.get("code", "")) for x in options]
    if "" in ids or len(ids) != len(set(ids)):
        raise ValueError("item ids must be non-empty and unique")
    if "" in keys or len(keys) != len(set(keys)) or any(k not in "0123456789" or len(k) != 1 for k in keys):
        raise ValueError("option keys must be unique digits 0-9")
    if "" in codes or len(codes) != len(set(codes)):
        raise ValueError("option codes must be non-empty and unique")
    data["options"] = options
    return data


def _data_url(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def _embedded(data: dict, source: Path) -> dict:
    result = json.loads(json.dumps(data))
    for item in result["items"]:
        for scan in item.get("scans", []):
            picture = (source.parent / scan.pop("path")).resolve()
            if not picture.is_file():
                raise FileNotFoundError(picture)
            scan["src"] = _data_url(picture)
    identity = json.dumps(data["items"], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    result["storage_key"] = f"check-page:{data['name']}:{hashlib.sha256(identity).hexdigest()[:16]}"
    return result


def _safe_json(value: object) -> str:
    # HTML parsers recognize </script> even inside a JavaScript string.
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


CSS = r"""
*{box-sizing:border-box}html,body{height:100%;margin:0}body{font:16px/1.4 system-ui,sans-serif;color:#202124;background:#eceff1;overflow:hidden}
#status{display:none;position:fixed;inset:0 auto auto 0;width:100%;padding:8px;background:#a40000;color:white;z-index:9;text-align:center}
header{height:58px;display:flex;align-items:center;gap:12px;padding:8px 14px;background:white;border-bottom:1px solid #bbb}header strong{flex:1}button,input{font:inherit}button{cursor:pointer}
#main{height:calc(100% - 198px);display:grid;grid-template-columns:1fr 1fr;gap:8px;padding:8px}.pane{background:white;border:1px solid #c8c8c8;border-radius:6px;overflow:auto;padding:14px}.scan{background:#dfe3e6}
.picture{position:relative;overflow:hidden;margin:0 auto 15px;background:white}.picture img{display:block;width:100%;position:absolute;left:0;cursor:zoom-in}.picture.full img{position:relative}.picture.zoom img{width:180%;max-width:none}.picture.zoom{overflow:auto}.caption{font-size:13px;color:#555;margin-bottom:4px}
h2{margin-top:0}h3{margin:18px 0 5px}p{white-space:pre-wrap}table{border-collapse:collapse;margin:10px 0;max-width:100%}td,th{border:1px solid #aaa;padding:5px 9px;text-align:right}td:first-child,th:first-child{text-align:left}.changed{background:#ffe27a;outline:2px solid #cc9700}.mark{background:#fff176}.compare{display:grid;grid-template-columns:1fr 1fr;gap:14px}.compare>div{min-width:0}details{margin-top:18px;border-top:1px solid #ddd;padding-top:8px}pre{white-space:pre-wrap}
#bar{height:96px;background:white;border-top:1px solid #aaa;padding:7px 12px;display:flex;align-items:center;gap:7px;overflow-x:auto}.option{flex:1 1 105px;min-width:105px;max-width:210px;height:76px;padding:4px 6px;font-size:15px;line-height:1.15;border:2px solid #777;border-radius:7px;background:#fafafa;font-weight:600}.option b{font-size:20px;margin-right:5px}.option.on{background:#1769aa;color:white;border-color:#0d4778}.grow{flex:1;min-width:8px}#comment{width:220px;height:68px;padding:7px;resize:none}.nav{height:44px;padding:4px 12px;display:flex;align-items:center;gap:8px;background:#f8f8f8;border-top:1px solid #ccc}.nav button{padding:6px 12px}#question{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
@media(max-width:850px){#main{grid-template-columns:1fr}.pane.output{display:none}.option{min-width:105px}#comment{width:160px}}
"""


JS = r"""
const DATA=__DATA__;const SAVED_ANSWERS={};const answers=Object.assign({},SAVED_ANSWERS), options=DATA.options, items=DATA.items;
const SERVED=typeof location!=='undefined'&&location.protocol!=='file:'&&/^\/check\/\d+$/.test(location.pathname);
let sending=false,sendAgain=false,finishWanted=false,retryTimer=null;
let index=0, full=false;
const $=q=>document.querySelector(q), el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n};
function saved(){if(SERVED)return true;try{const x=JSON.parse(localStorage.getItem(DATA.storage_key)||'{}');Object.assign(answers,x);return true}catch(e){$('#status').style.display='block';$('#status').textContent='Answers cannot be saved in this browser. Export before closing this page.';return false}}
function saveLabel(text,bad=false){const n=$('#save-state');if(n){n.textContent=text;n.style.color=bad?'#a40000':''}}
function sendLatest(finished=false){if(!SERVED)return;finishWanted=finishWanted||finished;sendAgain=true;saveLabel('not saved',true);if(sending)return;sending=true;sendAgain=false;const finishing=finishWanted;finishWanted=false;fetch('/api'+location.pathname,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({answers,finished:finishing})}).then(r=>{if(!r.ok)throw Error(r.status);saveLabel('saved');sending=false;if(finishing){location.href='/';return}if(sendAgain||finishWanted)sendLatest()}).catch(()=>{sending=false;finishWanted=finishWanted||finishing;saveLabel('not saved',true);clearTimeout(retryTimer);retryTimer=setTimeout(()=>sendLatest(),1500)})}
function persist(){try{localStorage.setItem(DATA.storage_key,JSON.stringify(answers))}catch(e){if(!SERVED){$('#status').style.display='block';$('#status').textContent='Answers cannot be saved in this browser. Export before closing this page.'}}sendLatest()}
function answer(item){return answers[item.id]||(answers[item.id]={codes:[],comment:''})}
function addText(parent,tag,text,cls){const n=el(tag,cls,text||'');parent.append(n);return n}
function markText(node,needles){if(!needles||!needles.length)return;const text=node.textContent, ranges=[];needles.forEach(s=>{if(!s)return;let p=0;while((p=text.indexOf(s,p))>=0){ranges.push([p,p+s.length]);p+=s.length}});if(!ranges.length)return;ranges.sort((a,b)=>a[0]-b[0]);node.textContent='';let p=0;ranges.forEach(([a,b])=>{if(a<p)return;node.append(document.createTextNode(text.slice(p,a)),el('span','mark',text.slice(a,b)));p=b});node.append(document.createTextNode(text.slice(p)))}
function renderNote(parent,note,highlights,other){
  if(!note){addText(parent,'i','(no note)');return}
  const title=addText(parent,'h2',(note.number?note.number+' ': '')+(note.title||''));if(other&&(other.number!==note.number||other.title!==note.title))title.classList.add('changed');markText(title,highlights);
  const parts=[{heading:'',blocks:note.blocks||[]},...(note.subsections||[]).map(s=>({heading:s.heading,blocks:s.blocks||[]}))];
  parts.forEach((part,pi)=>{if(part.heading){const h=addText(parent,'h3',part.heading);markText(h,highlights)}part.blocks.forEach((b,bi)=>{if(b.type==='text'){const p=addText(parent,'p',b.text);if(changedText(other,pi,bi,b.text))p.classList.add('changed');markText(p,highlights)}else{if(b.label){const label=addText(parent,'strong',b.label);markText(label,highlights)}const t=el('table');const hr=el('tr');(b.headers||[]).forEach((v,ci)=>{const c=addText(hr,'th',v);if(changed(other,pi,bi,-1,ci,v))c.classList.add('changed');markText(c,highlights)});t.append(hr);(b.rows||[]).forEach((row,ri)=>{const tr=el('tr');row.forEach((v,ci)=>{const c=addText(tr,'td',v);if(changed(other,pi,bi,ri,ci,v))c.classList.add('changed');markText(c,highlights)});t.append(tr)});parent.append(t)}})});
}
function changed(other,pi,bi,ri,ci,value){if(!other)return false;const parts=[{blocks:other.blocks||[]},...(other.subsections||[])], b=parts[pi]&&parts[pi].blocks[bi];if(!b)return true;const theirs=ri<0?(b.headers||[])[ci]:((b.rows||[])[ri]||[])[ci];return theirs!==value}
function changedText(other,pi,bi,text){if(!other)return false;const parts=[{blocks:other.blocks||[]},...(other.subsections||[])],b=parts[pi]&&parts[pi].blocks[bi];return !b||b.type!=='text'||b.text!==text}
function scans(item){const pane=$('.scan');pane.textContent='';(item.scans||[]).forEach(s=>{addText(pane,'div',s.caption||'Scan','caption');const box=el('div','picture'),img=el('img');img.src=s.src;img.alt=s.caption||'scan';const top=Math.max(0,(s.top??0)-.04), bottom=Math.min(1,(s.bottom??1)+.04);function size(){box.classList.toggle('full',full||top===0&&bottom===1);if(full||top===0&&bottom===1){box.style.height='auto';img.style.top='0'}else{const h=img.offsetWidth*(img.naturalHeight/img.naturalWidth);box.style.height=(h*(bottom-top))+'px';img.style.top=(-h*top)+'px'}}img.onload=size;img.onclick=()=>{box.classList.toggle('zoom');size()};box.append(img);pane.append(box);size()})}
function render(){const item=items[index],a=answer(item);$('#progress').textContent=`${index+1} / ${items.length}`;$('#question').textContent=DATA.question||'Check this item';$('#comment').value=a.comment;$('#full').textContent=full?'Show cut (F)':'Show full page (F)';scans(item);const out=$('.output');out.textContent='';addText(out,'div',[item.id,item.meta].filter(Boolean).join(' · '),'caption');if(item.before||item.after){const cmp=el('div','compare'),before=el('div'),after=el('div');addText(before,'h3',(DATA.side_names||['Before','After'])[0]);addText(after,'h3',(DATA.side_names||['Before','After'])[1]);renderNote(before,item.before,item.highlight,item.after);renderNote(after,item.after,item.highlight,item.before);cmp.append(before,after);out.append(cmp)}else renderNote(out,item.note,item.highlight);if(item.hint){const d=el('details');addText(d,'summary','Hint (open after deciding)');addText(d,'pre',item.hint);out.append(d)}document.querySelectorAll('.option').forEach(b=>b.classList.toggle('on',a.codes.includes(b.dataset.code)))}
function toggle(code){const a=answer(items[index]),o=options.find(x=>x.code===code);if(a.codes.includes(code))a.codes=a.codes.filter(x=>x!==code);else if(o.exclusive)a.codes=[code];else{a.codes=a.codes.filter(c=>!options.find(x=>x.code===c).exclusive);a.codes.push(code)}persist();render()}
function go(delta){index=Math.max(0,Math.min(items.length-1,index+delta));render()}
function nextUnanswered(){const n=items.findIndex((x,i)=>i>index&&!answer(x).codes.length);const wrap=items.findIndex(x=>!answer(x).codes.length);if(n>=0||wrap>=0){index=n>=0?n:wrap;render()}}
function csvText(){const quote=v=>'"'+String(v??'').replaceAll('"','""')+'"',head=['id','filing_id','group','number','title','codes','options','comment'],rows=items.map(x=>{const a=answer(x),codes=a.codes.join('; '),labels=a.codes.map(c=>(options.find(o=>o.code===c)||{}).label||c).join('; ');return [x.id,x.filing_id,x.group,x.number,x.title,codes,labels,a.comment].map(quote).join(',')});return '\ufeff'+[head.join(','),...rows].join('\r\n')+'\r\n'}
function exportCsv(){const unanswered=items.filter(x=>!answer(x).codes.length).length;if(unanswered&&!confirm(`${unanswered} item(s) are unanswered and will have empty codes. Export anyway?`))return;const a=el('a');a.href=URL.createObjectURL(new Blob([csvText()],{type:'text/csv;charset=utf-8'}));a.download=DATA.name+'_results.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),10000)}
function finishCheck(){const unanswered=items.filter(x=>!answer(x).codes.length).length;if(unanswered&&!confirm(`${unanswered} item(s) are unanswered and will have empty codes. Finish anyway?`))return;sendLatest(true)}
options.forEach(o=>{const b=el('button','option');b.dataset.code=o.code;b.append(el('b','',o.key),document.createTextNode(o.label));b.onclick=()=>toggle(o.code);$('#choices').append(b)});saved();const first=items.findIndex(x=>!answer(x).codes.length);index=first<0?0:first;
$('#comment').oninput=e=>{answer(items[index]).comment=e.target.value;persist()};$('#comment').onkeydown=e=>{if(e.key==='Escape'){e.target.blur();e.preventDefault()}};$('#next').onclick=()=>go(1);$('#back').onclick=()=>go(-1);$('#unanswered').onclick=nextUnanswered;$('#export').textContent=SERVED?'Finish':'Export CSV';$('#export').onclick=SERVED?finishCheck:exportCsv;$('#full').onclick=()=>{full=!full;render()};
document.addEventListener('keydown',e=>{if(e.target.matches('textarea,input'))return;if(options.some(o=>o.key===e.key)){toggle(options.find(o=>o.key===e.key).code);e.preventDefault()}else if(e.key==='Enter'){go(e.shiftKey?-1:1);e.preventDefault()}else if(e.key==='ArrowLeft'){go(-1);e.preventDefault()}else if(e.key.toLowerCase()==='f'){full=!full;render();e.preventDefault()}});render();
if(typeof module!=='undefined')module.exports={toggle,csvText,answer,changed,changedText};
"""


def build(items_path: str | Path, out: str | Path | None = None) -> Path:
    source = Path(items_path).resolve()
    data = _embedded(_read_items(source), source)
    if not data["items"]:
        raise ValueError("items list is empty")
    destination = Path(out).resolve() if out else source.with_suffix(".html")
    script = JS.replace("__DATA__", _safe_json(data))
    page = f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>{html.escape(str(data['name']))} check</title><style>{CSS}</style></head><body>
<div id=status></div><header><strong id=question></strong><span id=save-state></span><span id=progress></span><button id=unanswered>Next unanswered</button><button id=full>Show full page (F)</button><button id=export>Export CSV</button></header>
<main id=main><div class="pane scan"></div><div class="pane output"></div></main><div id=bar><div id=choices style="display:contents"></div><span class=grow></span><textarea id=comment placeholder="Comment (Esc to leave)" aria-label=Comment></textarea></div>
<div class=nav><button id=back>← Back</button><button id=next>Next →</button><span>Keys 0–9 toggle · Enter next · Shift+Enter/← back</span></div><script>{script}</script></body></html>"""
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(page, encoding="utf-8")
    return destination


def _recorded_config(sample: dict, sample_path: Path, override: str | None) -> str | None:
    value = override or sample.get("config")
    if isinstance(value, dict):
        value = value.get("path")
    if value and not Path(value).is_absolute():
        value = str((ROOT / value).resolve())      # a sample may record it relative to the project
    return value


def _scan_cuts(entry: dict, note, cfg: dict) -> list[dict]:
    scans = [{"path": f"pictures/{name}", "caption": f"PDF page {entry['page'] + i}"} for i, name in enumerate(entry.get("pictures", []))]
    doc = load_pages(cfg, entry["filing_id"])
    marks = find_marks(doc, cfg)
    matches = [m for m in marks if m.kind == "note" and (m.number, m.title, m.page) == (note.number, note.title, note.page)]
    if len(matches) != 1:
        return scans
    start = matches[0]
    later = [m for m in marks if m.kind == "note" and (m.page, m.line) > (start.page, start.line)]
    end = later[0] if later else None       # the last note: everything below its heading stays visible
    try:
        top = doc.pages[start.page - 1].lines[start.line].y0 / doc.pages[start.page - 1].height
        bottom = doc.pages[end.page - 1].lines[end.line].y0 / doc.pages[end.page - 1].height if end else None
    except (IndexError, ZeroDivisionError):
        return scans
    for i, scan in enumerate(scans):
        page = entry["page"] + i
        if page == start.page:
            scan["top"] = top
        # A final picture after the note's first page stays whole, so that a note we ended too early is obvious.
        if end and page == end.page and (page == start.page or i < len(scans) - 1):
            scan["bottom"] = bottom
    return scans


def from_sample(directory: str | Path, include_all: bool = False, config: str | None = None) -> tuple[Path, Path]:
    folder = Path(directory).resolve()
    sample_path = folder / "sample.json"
    sample = json.loads(sample_path.read_text(encoding="utf-8"))
    entries = sample.get("notes", sample.get("items", []))
    with (folder / "differences.csv").open(newline="", encoding="utf-8-sig") as handle:
        differences = {row["id"]: row for row in csv.DictReader(handle)}
    if include_all:
        selected = list(entries)
    else:
        unread = [x for x in entries if differences.get(x["id"], {}).get("verdict") == "not read yet"]
        if unread:
            print(f"{len(unread)} notes left out: the second reader has not read them")
        changed = [x for x in entries if differences.get(x["id"], {}).get("verdict") not in ("same", "not read yet")]
        same = [x for x in entries if differences.get(x["id"], {}).get("verdict") == "same"]
        count = min(len(same), max(5, (len(same) + 9) // 10))
        selected = changed + random.Random(7).sample(same, count)
    selected.sort(key=lambda x: random.Random(str(x["id"]) + "order").random())
    cfg = load_config(_recorded_config(sample, sample_path, config))
    results = {r.meta.filing_id: r for r in iter_results(cfg, sorted({x["filing_id"] for x in selected}))}
    items = []
    for entry in selected:
        result = results.get(entry["filing_id"])
        if result is None:
            raise FileNotFoundError(f"result not found for {entry['filing_id']}")
        try:
            note = result.notes[int(entry["index"])]
        except IndexError as exc:
            raise ValueError(f"{entry['id']}: note index no longer exists") from exc
        if (note.number, note.title, note.page) != (entry["number"], entry["title"], entry["page"]):
            raise ValueError(f"{entry['id']}: number, title or page changed after the sample was drawn")
        row = differences.get(entry["id"], {})
        items.append({
            "id": entry["id"], "filing_id": entry["filing_id"], "group": entry.get("group", ""),
            "number": note.number, "title": note.title, "meta": f"{result.meta.crn}, {result.meta.year or ''}".rstrip(", "),
            "scans": _scan_cuts(entry, note, cfg), "note": to_dict(note), "hint": row.get("details", ""),
        })
    payload = {"name": folder.name, "question": "Is the right side the same as the note on the scan?", "items": items}
    items_path = folder / "items.json"
    items_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return items_path, build(items_path, folder / "check.html")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="build a self-contained page from an items JSON file")
    b.add_argument("items"); b.add_argument("--out")
    s = sub.add_parser("from-sample", help="adapt a drawn review round and build its page")
    s.add_argument("directory"); s.add_argument("--all", action="store_true", dest="include_all"); s.add_argument("--config")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "build":
        print(build(args.items, args.out))
    else:
        items, page = from_sample(args.directory, args.include_all, args.config)
        print(items); print(page)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
