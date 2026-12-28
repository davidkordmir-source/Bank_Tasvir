"""Small local workspaces, live saved queries and review status. No raster copies in SQLite."""
import base64
from html import escape
import json
import sqlite3

from rasterio.errors import RasterioError

from . import archive_index, catalog, districts, facets, geo
from .duplicates import checked_path

FILTERS = {"country","region","q","root_id","project","view","review","sensor","max_cloud",
           "max_resolution","bands","acquired_from","acquired_to","from","to","sort","bbox"}
OPTIONS = {"view":{"all","missing","failed","cloudy","estimated","unknown","duplicates","favorites"},
           "review":{"pending","done"}, "bands":{"single","multi"}, "sort":set(catalog.SORTS)|{"best"}}
ACTIVE = facets.LIVE+" AND "+facets.ACTIVE
HTML = """<!doctype html><html dir="rtl" lang="fa"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>بانک تصویر • گزارش</title><style>
body{max-width:980px;margin:auto;padding:2rem;color:#133340;font:16px/1.85 Tahoma,sans-serif}
h1,h2{line-height:1.5;color:#155b57}article{break-inside:avoid;border-top:2px solid #299a87;padding:1em 0}
figure{margin:0;position:relative;display:inline-block;max-width:100%;direction:ltr}img{display:block;max-width:100%;max-height:55vh}
b{position:absolute;background:#12384d;border:2px solid white;border-radius:50%;color:white;
width:24px;text-align:center;line-height:24px;transform:translate(-50%,-50%);print-color-adjust:exact}
p,li,h2{overflow-wrap:anywhere;white-space:pre-wrap}small{color:#476477}
@media print{body{padding:0;font-size:11pt}article+article{break-before:page}img{max-height:130mm}}
</style><body>"""


def text(value, length=120, empty=False):
    if not isinstance(value,str) or len(value)>length or not (empty or value.strip()) or "\0" in value:
        raise ValueError("طول یا محتوای متن معتبر نیست.")
    return value.strip()


def filters(db, raw):
    if not isinstance(raw,dict) or raw.keys()-FILTERS:
        raise ValueError("فقط فیلترهای پایدار را می‌توان ذخیره کرد.")
    result = {}
    for key,value in raw.items():
        if value in (None,""):
            continue
        value = text(str(value) if isinstance(value,(int,float)) else value, 120 if key=="sensor" else 256)
        if key in OPTIONS and value not in OPTIONS[key]:
            raise ValueError("فیلتر نامعتبر است.")
        result[key] = value
    if key := result.get("project"):
        if not key.startswith("district:"):
            raise ValueError("ابتدا محدوده را به عنوان منطقه ذخیره کنید.")
        districts.resolve(db,key)
    if root := result.get("root_id"):
        if not db.execute("SELECT 1 FROM roots WHERE id=? AND id>0",(int(root),)).fetchone():
            raise ValueError("پوشه یافت نشد.")
    catalog.criteria(result)
    if any(result.get(a,"")>result.get(b,"~") for a,b in
           (("from","to"),("acquired_from","acquired_to"))):
        raise ValueError("بازهٔ تاریخ نامعتبر است.")
    return result


def board(db):
    result = []
    for row in db.execute(f"""SELECT images.*,board.note,board.marks,
             ({ACTIVE} AND board.mtime IS images.mtime AND board.size IS images.size
             AND (coalesce(board.file_key,'')='' OR board.file_key IS images.file_key)) available
             FROM board JOIN images ON images.id=board.image_id
             WHERE images.hidden=0 AND images.root_id NOT IN (SELECT root_id FROM removed_roots) ORDER BY board.id LIMIT 24"""):
        item = archive_index.decorate(db,dict(row))
        item.pop("outline",None)
        item["marks"] = json.loads(item["marks"])
        item["available"] = bool(item["available"])
        result.append(item)
    return result


def state(db,scanner):
    status = scanner.snapshot()
    counts = facets.counts(db)
    counts["reviewed"] = db.execute(f"SELECT count(*) FROM images WHERE {ACTIVE} AND reviewed=1").fetchone()[0]
    counts["duplicates"] = db.execute(f"SELECT coalesce(sum(n),0) FROM ({archive_index.GROUPS})").fetchone()[0]
    counts["new"] = db.execute(f"""SELECT count(*) FROM images WHERE {ACTIVE} AND added>0
                              AND added>=unixepoch()-604800""").fetchone()[0]
    sources = catalog.sources(db)
    for source in sources:
        offline = source["path"] in status["offline"]
        usage = scanner.storage.get(source["id"]) if source["enabled"] and not offline else None
        source.update(offline=offline,checking=source["id"] in status["checking"],
                      free=usage[1] if usage else None,capacity=usage[2] if usage else None)
    collections = []
    for row in db.execute("SELECT * FROM smart_sets ORDER BY name"):
        saved = json.loads(row["filters"])
        if key := saved.get("project"):
            # Keep following a named region through a geometry edit. Deleted
            # regions must never silently expand to the entire archive.
            identifier = int(key.split(":")[1])
            district = db.execute("SELECT signature FROM districts WHERE id=?", (identifier,)).fetchone()
            if district:
                saved["project"] = f"district:{identifier}:{district[0]}"
        collections.append(dict(id=row["id"],name=row["name"],filters=saved))
    return dict(counts=counts,sources=sources,collections=collections,board=board(db),
                hashing=scanner.duplicates.snapshot())


def marks(values):
    if not isinstance(values,list) or len(values)>32:
        raise ValueError("برای هر تصویر حداکثر ۳۲ نشانه مجاز است.")
    result = []
    for mark in values:
        x,y = float(mark["x"]),float(mark["y"])
        if not 0<=x<=1 or not 0<=y<=1:
            raise ValueError("جای نشانه معتبر نیست.")
        result.append(dict(x=x,y=y,text=text(mark.get("text",""),120,True)))
    return json.dumps(result,ensure_ascii=False)


def modify(db, scanner, body):
    action = body["action"]
    identifier = body.get("id")
    if identifier is not None and (type(identifier) is not int or identifier<1):
        raise ValueError("شناسه معتبر نیست.")
    if action in ("hash","stop"):
        if action=="hash":
            scanner.duplicates.start()
        else:
            scanner.duplicates.stop.set()
        return {"ok":True}
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if action=="save":
        name = text(body["name"])
        params = json.dumps(filters(db,body.get("filters",{})), ensure_ascii=False)
        try:
            if identifier:
                cursor = db.execute("UPDATE smart_sets SET name=?,filters=? WHERE id=?",(name,params,identifier))
            else:
                if db.execute("SELECT count(*) FROM smart_sets").fetchone()[0]>=256:
                    raise ValueError("حداکثر ۲۵۶ مجموعه مجاز است.")
                cursor = db.execute("INSERT INTO smart_sets(name,filters) VALUES(?,?)",(name,params))
        except sqlite3.IntegrityError:
            raise ValueError("این نام قبلاً ثبت شده است.") from None
    elif action=="delete":
        cursor = db.execute("DELETE FROM smart_sets WHERE id=?",(identifier,))
    elif action=="review" and type(body.get("reviewed")) is bool:
        cursor = db.execute(f"UPDATE images SET reviewed=? WHERE id=? AND {ACTIVE}",(body["reviewed"],identifier))
    elif action=="pin":
        if db.execute("SELECT 1 FROM board WHERE image_id=?",(identifier,)).fetchone():
            return {"ok":True}
        if db.execute("SELECT count(*) FROM board").fetchone()[0]>=24:
            raise ValueError("میز کار تا ۲۴ تصویر گنجایش دارد.")
        cursor = db.execute(f"""INSERT INTO board(image_id,mtime,size,file_key)
                    SELECT id,mtime,size,file_key FROM images WHERE id=? AND {ACTIVE}""",(identifier,))
    elif action=="unpin":
        cursor = db.execute("""DELETE FROM board WHERE image_id=? AND image_id IN
                            (SELECT id FROM images WHERE hidden=0 AND root_id NOT IN
                             (SELECT root_id FROM removed_roots))""",(identifier,))
    elif action=="note":
        cursor = db.execute("""UPDATE board SET note=?,marks=? WHERE image_id=?
                            AND image_id IN (SELECT id FROM images WHERE hidden=0
                            AND root_id NOT IN (SELECT root_id FROM removed_roots))""",
                            (text(body["note"],2000,True),marks(body.get("marks",[])),identifier))
    else:
        raise ValueError("عملیات ناشناخته است.")
    if not cursor.rowcount:
        raise ValueError("مورد انتخابی در فهرست نیست.")
    return {"ok":True}


def report(db):
    cards = board(db)
    if not cards:
        raise ValueError("میز کار خالی است.")
    parts = [HTML, "<h1>بانک تصویر • گزارش تصویری</h1>"]
    for item in cards:
        parts.append("<article><h2>"+escape(item["name"])+"</h2>")
        preview = None
        if item["available"]:
            try:
                preview = geo.render(checked_path(item),1200)
                checked_path(item)
            except (ValueError,OSError,RasterioError,IndexError):
                preview = None
        if preview:
            parts.append('<figure><img alt="" src="data:image/jpeg;base64,'+
                         base64.b64encode(preview).decode()+'">')
            for i, mark in enumerate(item["marks"],1):
                parts.append(f"""<b style="left:{100*mark['x']:.4f}%;top:{100*mark['y']:.4f}%">{i}</b>""")
            parts.append("</figure><br><small>برداشت "+escape(item["acquired"] or "نامشخص")+
                         " • سنجنده "+escape(item["sensor"] or "نامشخص")+"</small>")
        else:
            parts.append("<p>نسخهٔ اصلی در دسترس نیست یا تغییر کرده است.</p>")
        parts.append("<p>"+escape(item["note"])+"</p><ol>")
        parts.extend("<li>"+escape(m["text"])+"</li>" for m in item["marks"])
        parts.append("</ol></article>")
    return ("".join(parts)+"</body></html>").encode()
