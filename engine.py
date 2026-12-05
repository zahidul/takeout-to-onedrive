#!/usr/bin/env python3
"""Takeout to OneDrive engine. Nothing in the Takeout is changed; nothing is ever deleted.

  python3 engine.py plan|download|sort|copy|fixdates|onedrive|review config.json [--run]

Without --run each step is a dry run. Shared record: <result>/Report/state.json.
Prints one JSON object per line on stdout for the app to read."""
import os, sys, re, json, csv, hashlib, shutil, time, struct, collections, bisect, random, datetime as D

def emit(**k): print(json.dumps(k), flush=True)

PHOTO = ('.jpg', '.jpeg', '.heic', '.png', '.gif', '.webp')
VIDEO = ('.mp4', '.mov', '.mpg', '.mpeg', '.3gp', '.avi', '.m4v')
JRE = re.compile(r'^(.*)\.supplemental-metadata(?:\((\d+)\))?\.json$', re.I)
FULL = re.compile(r'(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})[_-](\d{2})(\d{2})(\d{2})(?:\d{3})?(?!\d)')
DATEONLY = re.compile(r'(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})(?!\d)')
BUCKETS = ('Output', 'Duplicate', 'Error', 'ToDownload', 'Report')

TPL_COMPUTER = {"title": "", "description": "", "imageViews": "0",
    "creationTime": {"timestamp": "", "formatted": ""}, "photoTakenTime": {"timestamp": "", "formatted": ""},
    "geoData": {"latitude": 0.0, "longitude": 0.0, "altitude": 0.0, "latitudeSpan": 0.0, "longitudeSpan": 0.0},
    "url": "", "googlePhotosOrigin": {"webUpload": {"computerUpload": {}}}}
TPL_PHONE = dict(TPL_COMPUTER, googlePhotosOrigin={"mobileUpload": {"deviceFolder": {"localFolderName": ""}, "deviceType": "ANDROID_PHONE"}})
CAMERA_APP = {"androidPackageName": "com.sec.android.app.camera"}

# ---------- small helpers ----------
def sha1(p):
    h = hashlib.sha1()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(8 << 20), b''): h.update(c)
    return h.hexdigest()

def fmt(ts):
    d = D.datetime.fromtimestamp(ts, D.timezone.utc); h = d.hour % 12 or 12
    return f"{d:%b} {d.day}, {d.year}, {h}:{d:%M:%S} {'AM' if d.hour < 12 else 'PM'} UTC"

def exif_date(p):
    """DateTimeOriginal (or DateTime) from a JPEG, no libraries needed."""
    try:
        with open(p, 'rb') as f: data = f.read(256 * 1024)
        i = data.find(b'Exif\x00\x00')
        if i < 0: return None
        t = data[i + 6:]; e = '<' if t[:2] == b'II' else '>'
        u16 = lambda o: struct.unpack(e + 'H', t[o:o + 2])[0]; u32 = lambda o: struct.unpack(e + 'I', t[o:o + 4])[0]
        def ifd(o):
            out = {}
            for k in range(u16(o)):
                a = o + 2 + 12 * k; out[u16(a)] = (u16(a + 2), u32(a + 4), a + 8)
            return out
        def text(entry):
            typ, cnt, a = entry; off = u32(a) if cnt > 4 else a
            return t[off:off + cnt].split(b'\x00')[0].decode('ascii', 'ignore')
        root = ifd(u32(4)); val = None
        if 0x8769 in root:
            sub = ifd(u32(root[0x8769][2]))
            if 0x9003 in sub: val = text(sub[0x9003])
        if not val and 0x0132 in root: val = text(root[0x0132])
        return D.datetime.strptime(val.strip(), '%Y:%m:%d %H:%M:%S') if val else None
    except Exception:
        return None

def mp4_date(p):
    """Creation time (UTC) from an MP4/MOV 'mvhd' box."""
    try:
        with open(p, 'rb') as f:
            size = os.path.getsize(p); pos = 0
            while pos < size:
                f.seek(pos); h = f.read(16)
                if len(h) < 8: return None
                n, typ = struct.unpack('>I4s', h[:8]); hdr = 8
                if n == 1: n = struct.unpack('>Q', h[8:16])[0]; hdr = 16
                if n == 0: n = size - pos
                if typ == b'moov':
                    f.seek(pos + hdr); body = f.read(min(n - hdr, 4 << 20)); j = body.find(b'mvhd')
                    if j < 0: return None
                    v = body[j + 4]
                    secs = struct.unpack('>Q', body[j + 8:j + 16])[0] if v == 1 else struct.unpack('>I', body[j + 8:j + 12])[0]
                    if secs == 0: return None
                    return D.datetime(1904, 1, 1, tzinfo=D.timezone.utc) + D.timedelta(seconds=secs)
                pos += n
    except Exception:
        return None


NUM = re.compile(r'\(\d+\)')
EXIF_EXT = ('.3gp', '.dng', '.gif', '.heic', '.jpeg', '.jpg', '.m4v', '.mov', '.mp4', '.png', '.tif')
VIDEO_TAGS = ('.3gp', '.m4v', '.mov', '.mp4')
SAME_EXT = [('.jpg', '.jpeg'), ('.tif', '.tiff'), ('.m4v', '.mp4'), ('.mov', '.mp4')]

def find_json(media, jsons, lower):
    """Same rules as the gophix fork: supplemental names (any case), then the older names."""
    cands = [media + '.supplemental-metadata.json']
    m = NUM.search(media)
    if m: cands.append(media.replace(m.group(), '', 1) + '.supplemental-metadata' + m.group() + '.json')
    for c in cands:
        if c.lower() in lower: return lower[c.lower()]
    if media + '.json' in jsons: return media + '.json'
    if '-edited' in media: return find_json(media.replace('-edited', '', 1), jsons, lower)
    if m:
        c = media.replace(m.group(), '', 1) + m.group() + '.json'
        if c in jsons: return c
        if len(media) > 46 and media[:46] + m.group() + '.json' in jsons: return media[:46] + m.group() + '.json'
    if len(media) > 46 and media[:46] + '.json' in jsons: return media[:46] + '.json'
    base, ext = os.path.splitext(media)
    if ext.lower() == '.mp4':
        for e in ('.jpg', '.jpeg', '.heic'):
            for c in (base + e + '.json', base + e.upper() + '.json'):
                if c in jsons: return c
    return None

def same_ext(a, b):
    a, b = a.lower(), b.lower()
    return a == b or (a, b) in SAME_EXT or (b, a) in SAME_EXT

class ExifTool:
    """One long-running ExifTool (-stay_open), so each file costs milliseconds, not a Perl start-up."""
    def __init__(self, path, tz):
        import subprocess
        env = dict(os.environ, TZ=tz)
        self.p = subprocess.Popen([path, '-stay_open', 'True', '-@', '-'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', env=env, bufsize=1)
    def run(self, args):
        self.p.stdin.write('\n'.join(args) + '\n-execute\n'); self.p.stdin.flush(); out = []
        while True:
            line = self.p.stdout.readline()
            if not line: raise Exception('ExifTool stopped unexpectedly')
            if line.strip() == '{ready}': return ''.join(out)
            out.append(line)
    def value(self, args):
        """One tag value. (-q would also hide the {ready} signal, so warnings are filtered out instead.)"""
        lines = [l.strip() for l in self.run(['-m', '-s3'] + args).splitlines()]
        lines = [l for l in lines if l and not l.startswith(('Warning', 'Error'))]
        return lines[-1] if lines else ''
    def close(self):
        try: self.p.stdin.write('-stay_open\nFalse\n'); self.p.stdin.flush(); self.p.wait(timeout=10)
        except Exception: self.p.kill()

def has_location(jpath):
    try: g = json.load(open(jpath, encoding='utf-8')).get('geoData', {})
    except Exception: return False
    return bool(g.get('latitude') or g.get('longitude'))


# ============================ shared state ============================
def paths(cfg):
    SRC = os.path.abspath(os.path.expanduser(cfg['takeout_dir']))
    DST = os.path.abspath(os.path.expanduser(cfg['dest_dir']))
    REP = os.path.join(DST, 'Report'); OUT = os.path.join(DST, 'Output')
    os.makedirs(REP, exist_ok=True)
    return SRC, DST, REP, OUT

def load_state(REP):
    p = os.path.join(REP, 'state.json')
    return json.load(open(p, encoding='utf-8')) if os.path.exists(p) else None

def save_state(REP, st):
    p = os.path.join(REP, 'state.json'); tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f: json.dump(st, f)
    os.replace(tmp, p)

def wcsv(REP, name, head, rows):
    with open(os.path.join(REP, name), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(head); w.writerows(rows)

def kind_of(name):
    l = name.lower()
    return 'video' if l.endswith(VIDEO) else 'photo'

def tz_name(cfg):
    """The configured timezone, else this computer's own (IANA name), else UTC."""
    if cfg.get('timezone'): return cfg['timezone']
    if os.environ.get('TZ') and '/' in os.environ['TZ']: return os.environ['TZ']
    try:
        p = os.path.realpath('/etc/localtime')
        if 'zoneinfo/' in p: return p.split('zoneinfo/', 1)[1]
    except Exception: pass
    return 'UTC'

def tz_of(cfg):
    from zoneinfo import ZoneInfo
    return ZoneInfo(tz_name(cfg))

ispf = lambda f: f.startswith('Photos from')
norm = lambda s: re.sub(r'[&\-_]', '_', s.strip()).lower()
PFX = ('Same-', 'Synced-')
def unprefix(d):
    for p in PFX:
        if d.startswith(p): return d[len(p):]
    return d

PLAN_OPTIONS = {'include_videos': True, 'duplicate_rule': 'name_content', 'album_priority': True,
                'multi_album': 'keep_all', 'cross_folder_match': True, 'title_match': True}

def plan_changes(cfg, saved):
    """The settings that differ from the ones the saved plan was made with."""
    diff = [k for k, d in PLAN_OPTIONS.items() if cfg.get(k, d) != saved.get(k, d)]
    if os.path.abspath(os.path.expanduser(cfg['takeout_dir'])) != os.path.abspath(os.path.expanduser(saved.get('takeout_dir', ''))):
        diff.append('takeout_dir')
    return diff

def need_state(REP, step, cfg=None):
    st = load_state(REP)
    if not st: emit(type='error', message='Run step 1 · Plan first.'); return None
    # Never act on a plan made with other options: the plan must be made again first.
    changed = plan_changes(cfg, st.get('cfg', {})) if cfg else []
    if changed:
        emit(type='error', message='Plan options changed since the plan was saved (' + ', '.join(changed) + '). Run Plan again first.'); return None
    return st

# ============================ 1 · plan ============================
def plan(cfg, RUN):
    SRC, DST, REP, OUT = paths(cfg)
    if not os.path.isdir(SRC): emit(type='error', message=f'Takeout folder not found: {SRC}'); return
    exts = PHOTO + (VIDEO if cfg.get('include_videos', True) else ())
    emit(type='phase', name='Reading the Takeout')
    inv = []; ignored = []
    skip = {OUT, REP, os.path.join(DST, 'ToCopy'), os.path.join(DST, '.downloads')}
    for root, dirs, files in os.walk(SRC):
        dirs[:] = [d for d in dirs if os.path.join(root, d) not in skip]
        if os.path.basename(root) != 'Google Photos': continue
        label = os.path.relpath(os.path.dirname(root), SRC); label = '' if label == '.' else label
        for folder in sorted(dirs):
            fp = os.path.join(root, folder)
            for f in sorted(os.listdir(fp)):
                p = os.path.join(fp, f)
                if not os.path.isfile(p) or f.startswith('.'): continue
                inv.append(dict(t=label, folder=folder, name=f, path=p, size=os.path.getsize(p)))
        dirs[:] = []
        for f in files:
            if not f.startswith('.'): ignored.append((os.path.join(root, f), 'not inside an album or year folder'))
    if not inv: emit(type='error', message="No 'Google Photos' folders with files were found in the Takeout folder."); return

    rule = cfg.get('duplicate_rule', 'name_content')
    groups = collections.defaultdict(list)
    for e in inv: groups[(e['name'].lower(), e['size'])].append(e)
    need = [e for v in groups.values() if len(v) > 1 for e in v] if rule == 'name_content' else []
    emit(type='phase', name='Fingerprinting files that share a name', total=len(need)); H = {}
    for i, e in enumerate(need):
        H[e['path']] = sha1(e['path'])
        if i % 200 == 0: emit(type='progress', done=i, total=len(need))
    cid = (lambda e: H.get(e['path']) or 'U:' + e['path']) if rule == 'name_content' else (lambda e: f"S:{e['size']}")
    tnum = lambda e: [int(x) if x.isdigit() else x for x in re.split(r'(\d+)', e['t'])]
    rank = lambda c: sorted(c, key=lambda e: (-e['size'], tnum(e)))

    emit(type='phase', name='Pairing photos with their json')
    M = collections.defaultdict(list); Jraw = []
    for e in inv:
        l = e['name'].lower()
        if l.endswith(exts): M[(e['folder'], l)].append(e)
        elif JRE.match(e['name']): Jraw.append(e)
        else: ignored.append((e['path'], 'not a photo, video or photo json'))
    J = collections.defaultdict(lambda: collections.defaultdict(list))
    for e in Jraw:
        m = JRE.match(e['name']); base, N = m.group(1), m.group(2); cand = []
        if N: s, x = os.path.splitext(base); cand.append(f"{s}({N}){x}".lower())
        cand.append(base.lower())
        k = next(((e['folder'], c) for c in cand if (e['folder'], c) in M), (e['folder'], cand[0]))
        J[k][e['name'].lower()].append(e)
    keep = {}; dups = []; flags = collections.defaultdict(list)
    def dup(e, why, kept): dups.append((e, why, kept['path'] if kept else ''))
    def best(c, why, media=True):
        w = rank(c)
        for o in w[1:]:
            if media:
                dup(o, why, w[0])
                if cid(o) != cid(w[0]): flags['same name, different content (bigger kept)'].append(o['path'])
        return w[0]
    win = {k: best(c, 'extra copy from another Takeout part') for k, c in M.items()}
    jwin = {k: [best(c, '', False) for c in jd.values()] for k, jd in J.items()}
    album = (lambda f: not ispf(f)) if cfg.get('album_priority', True) else (lambda f: True)
    tc = {}
    def taken(e):
        if e['path'] not in tc:
            try: tc[e['path']] = json.load(open(e['path'], encoding='utf-8'))['photoTakenTime']['timestamp']
            except Exception: tc[e['path']] = None
        return tc[e['path']]
    status = {}; byname = collections.defaultdict(list); extra = collections.defaultdict(list)
    for k in win:
        if album(k[0]): byname[k[1]].append(k); status[k] = 'ok'
    for n, ks in byname.items():
        ids = collections.defaultdict(list)
        for k in ks: ids[cid(win[k])].append(k)
        for v in ids.values():
            if len(v) > 1:
                flags['same photo in several albums'].append(f"{win[v[0]]['name']}: " + ' | '.join(sorted(k[0] for k in v)))
                if cfg.get('multi_album', 'keep_all') == 'keep_one':
                    for k in sorted(v)[1:]: status[k] = ('dupalbum', win[sorted(v)[0]])
    pfbyname = collections.defaultdict(list)
    for k in win:
        if not album(k[0]): pfbyname[k[1]].append(k)
    pf_to_album = {}; adopted = set(); cross = cfg.get('cross_folder_match', True)
    if cross:
        for k, js in jwin.items():
            if k in M or not album(k[0]): continue
            t = taken(js[0])
            hits = [p for p in pfbyname.get(k[1], []) if p not in pf_to_album and any(taken(j) == t for j in jwin.get(p, []))] if t else []
            if len(hits) == 1:
                pf_to_album[hits[0]] = k; adopted.add(k)
                flags['year-folder photo placed in its album (same date taken)'].append(f"{k[0]}/{win[hits[0]]['name']}")
    placed = {}
    for k in sorted(win):
        if album(k[0]): continue
        w = win[k]; js = jwin.get(k, [])
        if k in pf_to_album:
            a = pf_to_album[k]; keep[w['path']] = dict(e=w, folder=a[0], jsons=[j['path'] for j in jwin[a]], why='placed in album by date'); continue
        match = [a for a in byname.get(k[1], []) if cid(win[a]) == cid(w)]
        if match:
            for a in match:
                if not jwin.get(a) and not extra[a] and js:
                    extra[a].extend(js); flags['album photo had no json, used the year-folder copy\'s json'].append(f"{a[0]}/{w['name']}")
            dup(w, 'already in album ' + ', '.join(a[0] for a in match), win[match[0]]); continue
        if byname.get(k[1]): flags['same name as an album photo, different content (kept)'].append(f"{k[0]}/{w['name']}")
        prev = placed.get((k[1], cid(w)))
        if prev and not cid(w).startswith('U:'): dup(w, 'same photo already in ' + prev[0], prev[1]); continue
        placed[(k[1], cid(w))] = (k[0], w)
        keep[w['path']] = dict(e=w, folder=k[0], jsons=[j['path'] for j in js], why='year folder')
    done_pfjson = set()
    for k, js in jwin.items():
        if k in M or album(k[0]) or not byname.get(k[1]): continue
        done_pfjson.add(k)
        if cross:
            no = [a for a in byname[k[1]] if not jwin.get(a) and not extra[a]]
            if no:
                t = taken(js[0]); ok = [a for a in no if any(taken(x) == t for x in jwin.get(a, []))] or no
                extra[ok[0]].extend(js); flags['album photo had no json, used json from the year folder'].append(f"{ok[0][0]}/{win[ok[0]]['name']}")
    for k, w in win.items():
        if not album(k[0]): continue
        s = status[k]
        if isinstance(s, tuple): dup(w, 'same photo kept in another album', s[1]); continue
        keep[w['path']] = dict(e=w, folder=k[0], jsons=[j['path'] for j in jwin.get(k, []) + extra.get(k, [])], why='album')
    orphan_json = [(k, js) for k, js in jwin.items() if k not in M and k not in adopted and k not in done_pfjson]
    # json title match: a json whose title names a kept photo without json
    missing = []; titled = 0
    nojson = collections.defaultdict(list)
    for p, it in keep.items():
        if not it['jsons']: nojson[it['e']['name'].lower()].append(p)
    for k, js in orphan_json:
        try: j = json.load(open(js[0]['path'], encoding='utf-8'))
        except Exception: j = {}
        title = j.get('title', '')
        cands = [p for p in nojson.get(title.lower(), []) if not keep[p]['jsons']] if cfg.get('title_match', True) else []
        if cands:
            it = keep[cands[0]]; it['jsons'] = [x['path'] for x in js]; titled += 1
            if ispf(it['folder']) and not ispf(k[0]): it['folder'] = k[0]
            flags['paired by the title inside the json'].append(f"{k[0]}/{title}"); continue
        missing.append(dict(folder=k[0], json=js[0]['path'], url=j.get('url', ''), title=title or k[1], kind=kind_of(title or k[1]),
                            taken=(j.get('photoTakenTime') or {}).get('timestamp', ''), done=False))
    items = []
    for p, it in sorted(keep.items(), key=lambda x: (x[1]['folder'], x[1]['e']['name'].lower())):
        e = it['e']
        items.append(dict(src=p, size=e['size'], cid=cid(e), folder=it['folder'], name=e['name'], kind=kind_of(e['name']),
                          json=it['jsons'][0] if it['jsons'] else None, why=it['why']))
    nodate = sum(1 for i in items if not i['json'])
    vids = sum(1 for i in items if i['kind'] == 'video')
    summary = dict(type='summary', step='plan', mode='run' if RUN else 'dry-run', files_found=len(inv), keep=len(items), videos=vids,
                   folders=len({i['folder'] for i in items}), duplicates=len(dups), missing=len(missing), no_json=nodate,
                   paired_by_title=titled, left=len(ignored), flags={k: len(v) for k, v in flags.items()},
                   total_files=len(items) + len(dups) + len(ignored), in_year=sum(1 for i in items if ispf(i['folder'])))
    wcsv(REP, 'Plan-files.csv', ['action', 'takeout file', 'folder', 'name', 'json', 'why'],
         [['keep', os.path.relpath(i['src'], SRC), i['folder'], i['name'], os.path.relpath(i['json'], SRC) if i['json'] else '(none: dated from name or camera)', i['why']] for i in items] +
         [['not copied', os.path.relpath(e['path'], SRC), e['folder'], e['name'], '', f"{why}; kept: {os.path.relpath(k, SRC) if k else ''}"] for e, why, k in dups] +
         [['missing', os.path.relpath(m['json'], SRC), m['folder'], m['title'], m['url'], 'Google did not export this photo'] for m in missing])
    wcsv(REP, 'Plan-ToCheck.csv', ['flag', 'item'], [[k, i] for k, v in flags.items() for i in v])
    wcsv(REP, 'Plan-NoAction.csv', ['file', 'why'], [[os.path.relpath(p, SRC), w] for p, w in ignored])
    if RUN:
        old = load_state(REP)
        if old and any(i.get('copied') for i in old['items']):
            # Files are already copied with the saved plan: show this plan, but keep the saved one.
            summary.update(mode='dry-run', not_saved='Output already has files copied with the saved plan, so this plan was not saved. To start again with these options, choose a new result folder.')
        else:
            save_state(REP, dict(version=2, cfg=cfg, items=items, dups=[[e['path'], why, k] for e, why, k in dups], missing=missing, done={'plan': True}))
    emit(**summary)

def action_log(rep, name, header):
    """Open a Logs- file for appending; write its header the first time."""
    p = os.path.join(rep, name); new = not os.path.exists(p) or os.path.getsize(p) == 0
    f = open(p, 'a', newline='', encoding='utf-8'); w = csv.writer(f)
    if new: w.writerow(header)
    return f, w

# ============================ 2 · download ============================
def jpeg_complete(p):
    with open(p, 'rb') as f: d = f.read()
    sos = d.find(b'\xff\xda'); return sos > 0 and d.find(b'\xff\xd9', sos) > 0

def mp4_complete(p):
    size = os.path.getsize(p); pos = 0; moov = False
    try:
        with open(p, 'rb') as f:
            while pos < size:
                f.seek(pos); h = f.read(16)
                if len(h) < 8: return False
                n, typ = struct.unpack('>I4s', h[:8])
                if n == 1: n = struct.unpack('>Q', h[8:16])[0]
                if n == 0: n = size - pos
                if n < 8 or pos + n > size: return False
                moov |= typ == b'moov'; pos += n
        return moov and pos == size
    except Exception: return False

def complete(p):
    l = p.lower()
    if l.endswith(('.jpg', '.jpeg')): return jpeg_complete(p)
    if l.endswith(('.mp4', '.mov', '.m4v', '.3gp')): return mp4_complete(p)
    return os.path.getsize(p) > 0

def estimate(missing, cfg):
    pause = cfg.get('dl_pause', 5); ph = sum(1 for m in missing if m['kind'] == 'photo'); vi = len(missing) - ph
    normal = ph * (pause + 4) + vi * (pause + 60)
    worst = ph * (pause + 2 * cfg.get('dl_photo_wait', 10) + 8) + vi * (pause + 2 * cfg.get('dl_video_wait', 300))
    return ph, vi, normal, worst

def download(cfg, RUN):
    SRC, DST, REP, OUT = paths(cfg); st = need_state(REP, 'download', cfg)
    if not st: return
    todo = [m for m in st['missing'] if not m['done'] and m['url']]
    ph, vi, normal, worst = estimate(todo, cfg)
    summary = dict(type='summary', step='download', mode='run' if RUN else 'dry-run', todo=len(todo), photos=ph, videos=vi,
                   est_normal=normal, est_worst=worst, downloaded=0, failed=0, retried=0)
    if not RUN or not todo:
        if not todo: summary['nothing_to_do'] = True
        emit(**summary); return
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    STAGE = os.path.join(DST, '.downloads'); PROFILE = os.path.expanduser('~/.takeout-onedrive/browser-profile')
    log, lw = action_log(REP, 'Logs-Download.csv', ['folder', 'file', 'link', 'result', 'detail', 'time'])
    done = failed = retried = 0
    with sync_playwright() as p:
        opts = dict(headless=False, accept_downloads=True, viewport=None,
                    ignore_default_args=['--enable-automation'], args=['--disable-blink-features=AutomationControlled'])
        if os.path.isdir('/Applications/Google Chrome.app'): opts['channel'] = 'chrome'
        if cfg.get('dl_executable'): opts.pop('channel', None); opts['executable_path'] = cfg['dl_executable']   # testing only
        if cfg.get('dl_headless'): opts['headless'] = True                                                     # testing only
        ctx = p.chromium.launch_persistent_context(PROFILE, **opts)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(cfg.get('dl_start_url', 'https://photos.google.com/'))
            emit(type='login')
            if sys.stdin.readline().strip() != 'start': raise KeyboardInterrupt
            emit(type='phase', name='Downloading', total=len(todo))
            for n, m in enumerate(todo, 1):
                wait = (cfg.get('dl_video_wait', 300) if m['kind'] == 'video' else cfg.get('dl_photo_wait', 10)) * 1000
                ok = False; detail = ''
                for attempt in ((1, 2) if cfg.get('dl_retry', True) else (1,)):
                    try:
                        page.goto(m['url'], wait_until='domcontentloaded', timeout=60000)
                        if 'accounts.google.com' in page.url:
                            emit(type='login'); sys.stdin.readline(); page.goto(m['url'], wait_until='domcontentloaded', timeout=60000)
                        try: page.wait_for_load_state('networkidle', timeout=15000)
                        except PWTimeout: pass
                        page.locator('body').click(position={'x': 5, 'y': 5})
                        with page.expect_download(timeout=wait) as dl:
                            page.keyboard.press('Shift+D')
                        d = dl.value
                        gext = os.path.splitext(d.suggested_filename)[1].lower(); text = os.path.splitext(m['title'])[1].lower()
                        name = m['title'] if (not gext or same_ext(gext, text)) else os.path.splitext(m['title'])[0] + gext
                        final = os.path.join(STAGE, m['folder'], name); os.makedirs(os.path.dirname(final), exist_ok=True)
                        part = final + '.part'; d.save_as(part)
                        if not complete(part): raise Exception('file incomplete (end-of-file check failed)')
                        os.replace(part, final); ok = True
                        m.update(done=True, file=final, size=os.path.getsize(final)); break
                    except PWTimeout:
                        detail = 'no download started (photo missing or not shared with this account)'
                    except Exception as ex:
                        detail = str(ex).splitlines()[0][:200]
                    if attempt == 1 and cfg.get('dl_retry', True): retried += 1
                if ok:
                    done += 1
                    st['items'].append(dict(src=m['file'], size=m['size'], cid='D:' + m['file'], folder=m['folder'], name=os.path.basename(m['file']),
                                            kind=kind_of(m['file']), json=m['json'], why='downloaded from Google Photos'))
                else: failed += 1; m['error'] = detail
                lw.writerow([m['folder'], m['title'], m['url'], 'downloaded' if ok else 'failed', detail, time.strftime('%F %T')]); log.flush()
                save_state(REP, st)
                emit(type='progress', done=n, total=len(todo), ok=done, failed=failed)
                if n < len(todo): time.sleep(cfg.get('dl_pause', 5))
        except KeyboardInterrupt: pass
        finally:
            ctx.close(); shutil.rmtree(PROFILE, ignore_errors=True)
    st['done']['download'] = True; save_state(REP, st)
    summary.update(downloaded=done, failed=failed, retried=retried); emit(**summary)

# ============================ 3 · move (year folders into albums) ============================
SEQ = re.compile(r'^([A-Za-z]+_?)(\d{4,5})(?:\(\d+\))?\.[A-Za-z0-9]+$')
def when(n):
    m = FULL.search(n)
    if m:
        try: return D.datetime(*map(int, m.groups()))
        except ValueError: return None
    return None

def sort(cfg, RUN):
    SRC, DST, REP, OUT = paths(cfg); st = need_state(REP, 'sort', cfg)
    if not st: return
    mode = cfg.get('move_mode', cfg.get('sort_mode', 'both'))
    items = st['items']
    albums = collections.defaultdict(list)
    for i in items:
        if not ispf(i['folder']): albums[i['folder']].append(i['name'])
    seq = collections.defaultdict(list); tl = []
    for a, names in albums.items():
        for n in names:
            m = SEQ.match(n)
            if m: seq[m.group(1).upper()].append((int(m.group(2)), a))
            w = when(n)
            if w: tl.append((w, a))
    for k in seq: seq[k].sort()
    tl.sort(); tk = [x[0] for x in tl]
    def years(a):
        m = re.match(r'^((?:19|20)\d{2})(?:\s*[-_]\s*(\d{1,4}))?', a)
        if not m: return None
        x = int(m.group(1)); y = m.group(2)
        if not y: return (x, x)
        y = int(y); y = y if y > 1900 else x // 10 * 10 + y if y < 10 else x // 100 * 100 + y
        return (x, max(x, y))
    def okyear(a, y):
        r = years(a); return r is None or r[0] <= y <= r[1]
    rows = []; moved = 0
    for i in items:
        if not ispf(i['folder']) or i.get('sorted') or mode == 'none': continue
        y = int(i['folder'][-4:]) if i['folder'][-4:].isdigit() else 0
        n = i['name']; res = None; m = SEQ.match(n)
        if m:
            L = [x for x in seq.get(m.group(1).upper(), []) if okyear(x[1], y)]; v = int(m.group(2))
            k = bisect.bisect_left(L, (v, '')); lo = L[k - 1] if k > 0 else None; hi = L[k] if k < len(L) else None
            if hi and hi[0] == v: hi = L[k + 1] if k + 1 < len(L) else None
            if lo and hi and lo[1] == hi[1] and hi[0] - lo[0] <= 40: res = (lo[1], 'high', f'between {lo[0]} and {hi[0]}')
            else:
                c = [x for x in (lo, hi) if x and abs(x[0] - v) <= 5]
                if len(c) == 1: res = (c[0][1], 'medium', f'next to {c[0][0]}')
        w = when(n)
        if not res and w:
            k = bisect.bisect_left(tk, w); lo = tl[k - 1] if k > 0 else None; hi = tl[k] if k < len(tl) else None
            g = lambda x: abs((x[0] - w).total_seconds()) / 3600
            if lo and hi and lo[1] == hi[1] and g(lo) <= 12 and g(hi) <= 12: res = (lo[1], 'high', f'taken between album photos ({g(lo):.1f} h / {g(hi):.1f} h)')
            else:
                c = sorted([x for x in (lo, hi) if x and g(x) <= 3], key=g)
                if c: res = (c[0][1], 'medium', f'{g(c[0]):.1f} h from an album photo')
        if res and (mode == 'both' or res[1] == 'high'):
            rows.append([i['folder'], n, res[0], res[1], res[2]])
            if RUN: i['folder'] = res[0]; i['sorted'] = res[1]
            moved += 1
        else: rows.append([i['folder'], n, '', 'stays', ''])
    wcsv(REP, 'Plan-ChecktoMove.csv', ['year folder', 'file', 'album', 'confidence', 'why'], rows)
    left = [r for r in rows if r[3] == 'stays']
    wa = sum(1 for r in left if re.match(r'^IMG-\d{8}-WA', r[1], re.I))
    if RUN: st['done']['sort'] = True; save_state(REP, st)
    total_moved = sum(1 for i in items if i.get('sorted')) + (0 if RUN else moved)   # includes moves from an earlier run
    emit(type='summary', step='move', mode='run' if RUN else 'dry-run', sorted=total_moved,
         high=sum(1 for r in rows if r[3] == 'high'), medium=sum(1 for r in rows if r[3] == 'medium'), stays=len(left), whatsapp=wa,
         year_total=total_moved + len(left))

# ============================ 3 · copy ============================
def copy(cfg, RUN):
    SRC, DST, REP, OUT = paths(cfg); st = need_state(REP, 'copy', cfg)
    if not st: return
    clash = cfg.get('clash', 'copy_prefix')
    items = st['items']
    # destinations (case-insensitive per folder)
    taken = collections.defaultdict(dict); plan = []; notc = []
    for i in sorted(items, key=lambda i: (i['folder'], i['name'].lower(), -i['size'])):
        if i.get('out'): taken[i['folder']][os.path.basename(i['out']).lower()] = i; continue
        seen = taken[i['folder']]; n = i['name']
        if n.lower() in seen:
            o = seen[n.lower()]
            if o['cid'] == i['cid'] and not o['cid'].startswith(('U:', 'D:')):
                notc.append([os.path.relpath(i['src'], SRC), 'identical photo already in this folder', o['name']]); i['skip'] = 'identical'; continue
            if clash == 'keep_bigger':
                notc.append([os.path.relpath(i['src'], SRC), 'same name, kept the bigger one', o['name']]); i['skip'] = 'smaller'; continue
            k = 1
            while True:
                n2 = ('Copy-' if k == 1 else f'Copy{k}-') + i['name']
                if n2.lower() not in seen: break
                k += 1
            n = n2
        seen[n.lower()] = i; plan.append((i, os.path.join(i['folder'], n)))
    for d in st['dups']: notc.append([os.path.relpath(d[0], SRC), d[1], os.path.relpath(d[2], SRC) if d[2] else ''])
    for m in st['missing']:
        if not m['done']: notc.append([os.path.relpath(m['json'], SRC), 'Google did not export it' + (f" (download failed: {m['error']})" if m.get('error') else ''), m.get('url', '')])
    wcsv(REP, 'Plan-Duplicate.csv', ['file', 'why', 'kept copy / link'], notc)
    total = sum(i['size'] for i, _ in plan if not i.get('copied'))
    summary = dict(type='summary', step='copy', mode='run' if RUN else 'dry-run', to_copy=len([1 for i, _ in plan if not i.get('copied')]),
                   bytes=total, not_copied=len(notc), folders=len({r.split(os.sep)[0] for _, r in plan}), keep=len(items))
    if not RUN: emit(**summary); return
    emit(type='phase', name='Copying and checking', total=len(plan))
    log, lw = action_log(REP, 'Logs-MoveCopy.csv', ['result', 'takeout file', 'copied to', 'sha1 / error', 'time'])
    done = 0; moved = 0; errors = 0; last = 0
    for n, (i, rel) in enumerate(plan, 1):
        if i.get('copied'): continue
        dst = os.path.join(OUT, rel)
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if not os.path.exists(dst):
                tmp = dst + '.partial'; shutil.copyfile(i['src'], tmp); shutil.copystat(i['src'], tmp); os.replace(tmp, dst)
            h = sha1(i['src'])
            if h != sha1(dst): raise Exception('copy does not match the original')
            i.update(out=rel, sha=h, copied=True); done += 1; moved += i['size']
            lw.writerow(['copied', os.path.relpath(i['src'], SRC), 'Output/' + rel, h, time.strftime('%F %T')])
        except Exception as ex:
            errors += 1; lw.writerow(['error', os.path.relpath(i['src'], SRC), 'Output/' + rel, str(ex), time.strftime('%F %T')])
        if time.time() - last > 0.5 or n == len(plan):
            last = time.time(); save_state(REP, st); log.flush(); emit(type='progress', done=n, total=len(plan), bytes=moved, total_bytes=total)
    st['done']['copy'] = errors == 0; save_state(REP, st)
    summary.update(copied=done, errors=errors); emit(**summary)

# ============================ 4 · fix dates ============================
def name_date(fn, TZ, chain):
    m = FULL.search(fn)
    if m:
        try: return D.datetime(*map(int, m.groups()), tzinfo=TZ), 'date and time in the file name'
        except ValueError: pass
    return None, ''

def fixdates(cfg, RUN):
    SRC, DST, REP, OUT = paths(cfg); st = need_state(REP, 'fixdates', cfg)
    if not st: return
    TZ = tz_of(cfg); ET = os.path.expanduser(cfg.get('exiftool') or 'exiftool')
    items = [i for i in st['items'] if i.get('copied')]
    todo = [i for i in items if not i.get('fixed')]
    nojson = sum(1 for i in todo if not i['json']); vids = sum(1 for i in todo if i['kind'] == 'video')
    summary = dict(type='summary', step='fixdates', mode='run' if RUN else 'dry-run', todo=len(todo), from_json=len(todo) - nojson, no_json=nojson, videos=vids, copied=len(items))
    if not RUN or not todo:
        if not todo: summary['nothing_to_do'] = True
        emit(**summary); return
    log, lw = action_log(REP, 'Logs-FixDate.csv', ['file', 'date source', 'time'])
    et = ExifTool(ET, tz_name(cfg))
    errors = renamed = sidecars = 0; src_count = collections.Counter(); last = 0
    emit(type='phase', name='Writing dates into the files', total=len(todo))
    try:
        for n, i in enumerate(todo, 1):
            path = os.path.join(OUT, i['out']); fn = os.path.basename(path); how = ''
            if cfg.get('fix_extensions', True):
                ext = '.' + et.value(['-FileTypeExtension', path]).lower()
                if len(ext) > 1 and not same_ext(os.path.splitext(fn)[1], ext):
                    base = os.path.splitext(path)[0]; new = base + ext; k = 0
                    while os.path.exists(new): k += 1; new = f'{base}-{k}{ext}'
                    os.rename(path, new); path = new; i['out'] = os.path.relpath(new, OUT); renamed += 1; how = f'extension fixed to {ext}; '
            video = path.lower().endswith(VIDEO_TAGS); target = path if path.lower().endswith(EXIF_EXT) else path + '.xmp'
            if target != path: sidecars += 1
            args = None
            if i['json']:
                args = (['-api', 'QuickTimeUTC'] if video else ['-d', '%s']) + ['-m', '-TagsFromFile', i['json'],
                        '-Title<Title', '-Description<Description', '-ImageDescription<Description', '-Caption-Abstract<Description',
                        '-AllDates<${PhotoTakenTimeTimestamp;$_=ConvertUnixTime($_,1)}' if video else '-AllDates<PhotoTakenTimeTimestamp']
                if (not cfg.get('skip_zero_gps', True)) or has_location(i['json']):
                    args += ['-GPSAltitude<GeoDataAltitude', '-GPSLatitude<GeoDataLatitude', '-GPSLatitudeRef<GeoDataLatitude',
                             '-GPSLongitude<GeoDataLongitude', '-GPSLongitudeRef<GeoDataLongitude']
                how += 'json'
            else:
                dt, w = name_date(fn, TZ, cfg.get('date_chain', 'full'))
                if not dt:
                    cam = et.value(['-DateTimeOriginal' if not video else '-QuickTime:CreateDate', path])
                    if cam: how += 'camera date already in the file'
                    elif cfg.get('date_chain', 'full') == 'full':
                        m = DATEONLY.search(fn)
                        if m:
                            try: dt = D.datetime(*map(int, m.groups()), tzinfo=TZ); w = 'day in the file name, 00:00'
                            except ValueError: pass
                if dt:
                    stamp = dt.strftime('%Y:%m:%d %H:%M:%S') + dt.strftime('%z')[:3] + ':' + dt.strftime('%z')[3:]
                    args = (['-api', 'QuickTimeUTC', f'-AllDates={stamp}'] if video else [f'-AllDates={dt.strftime("%Y:%m:%d %H:%M:%S")}']) + ['-m']
                    how += w
                elif not how.endswith('file'): how += 'no date found'
            ok = True
            if args:
                out = et.run(args + ['-overwrite_original', target])
                ok = ("weren't updated due to errors" not in out) and ('updated' in out or 'created' in out)
            src_count[how.split('; ')[-1] if ok else 'could not write (damaged file?)'] += 1
            if not ok: errors += 1
            i['fixed'] = True; i['date_source'] = how if ok else 'could not write (damaged file?)'
            lw.writerow([i['out'], i['date_source'], time.strftime('%F %T')])
            if time.time() - last > 0.5 or n == len(todo):
                last = time.time(); save_state(REP, st); log.flush(); emit(type='progress', done=n, total=len(todo))
        # sample check against the json
        Z = TZ; rnd = random.Random(7); sample = rnd.sample([i for i in items if i['json']], min(60, len([i for i in items if i['json']]))); good = checked = 0
        for i in sample:
            path = os.path.join(OUT, i['out'])
            if not path.lower().endswith(EXIF_EXT): continue
            try: ts = int(json.load(open(i['json'], encoding='utf-8'))['photoTakenTime']['timestamp'])
            except Exception: continue
            video = path.lower().endswith(VIDEO_TAGS)
            got = et.value(['-QuickTime:CreateDate' if video else '-EXIF:DateTimeOriginal', path])
            want = (D.datetime.fromtimestamp(ts, D.timezone.utc) if video else D.datetime.fromtimestamp(ts, Z)).strftime('%Y:%m:%d %H:%M:%S')
            if got: checked += 1; good += got == want
    finally:
        et.close()
    st['done']['fixdates'] = True; save_state(REP, st)
    summary.update(errors=errors, renamed=renamed, sidecars=sidecars, sources=dict(src_count), sample_checked=checked, sample_correct=good)
    emit(**summary)

# ============================ 5 · OneDrive ============================
def onedrive(cfg, RUN):
    SRC, DST, REP, OUT = paths(cfg); st = need_state(REP, 'onedrive', cfg)
    if not st: return
    OD = os.path.abspath(os.path.expanduser(cfg['onedrive_dir']))
    if not os.path.isdir(OD): emit(type='error', message=f'OneDrive folder not found: {OD}'); return
    emit(type='phase', name='Reading OneDrive (names and sizes only)')
    odf = {}; root = {}
    for e in os.listdir(OD):
        p = os.path.join(OD, e)
        if e.startswith('.'): continue
        if os.path.isdir(p):
            odf[e] = {f.lower(): (f, os.path.getsize(os.path.join(p, f))) for f in os.listdir(p) if not f.startswith('.') and os.path.isfile(os.path.join(p, f))}
        else: root[e.lower()] = (e, os.path.getsize(p))
    byn = {norm(k): k for k in odf}
    renames = st.setdefault('renames', {})            # Output folder -> current name with prefix
    mode = cfg.get('od_match', 'picture'); loose = cfg.get('od_loose', True)
    groups = collections.defaultdict(list)
    for i in st['items']:
        if i.get('copied'): groups[i['out'].split('/')[0] if '/' in i['out'] else i['out'].split(os.sep)[0]].append(i)
    rows = []; res = {}
    for folder, its in sorted(groups.items()):
        target = folder if folder in odf else byn.get(norm(folder))
        if not target: res[folder] = ('nomatch', None, []); rows += [[folder, os.path.basename(i['out']), '', 'no OneDrive folder'] for i in its]; continue
        files = odf[target]; missing = []
        for i in its:
            n = os.path.basename(i['out']); outsz = os.path.getsize(os.path.join(OUT, renames.get(folder, folder), n))
            hit = files.get(n.lower()); where = 'folder'
            if not hit and loose and n.lower() in root: hit = root[n.lower()]; where = 'Pictures (loose)'
            if not hit: missing.append(i); rows.append([folder, n, target, 'missing: to copy']); continue
            same = (hit[1] in (i['size'], outsz)) if mode == 'picture' else abs(hit[1] - outsz) <= 20 * 1024
            rows.append([folder, n, target, f'already there ({where})' if same else f'same name, different file ({where}): not replaced'])
        res[folder] = ('same' if not missing else 'sync', target, missing)
    wcsv(REP, 'Plan-onedrive.csv', ['Output folder', 'file', 'OneDrive folder', 'result'], rows)
    tocopy = sum(len(r[2]) for r in res.values() if r[0] == 'sync')
    summary = dict(type='summary', step='onedrive', mode='run' if RUN else 'dry-run', same=sum(1 for r in res.values() if r[0] == 'same'),
                   sync=sum(1 for r in res.values() if r[0] == 'sync'), nomatch=sum(1 for r in res.values() if r[0] == 'nomatch'),
                   to_copy=tocopy, already=sum(1 for r in rows if r[3].startswith('already')), different=sum(1 for r in rows if 'different' in r[3]),
                   od_only=len([k for k in odf if k not in {r[1] for r in res.values() if r[1]}]), loose=len(root))
    if not RUN: emit(**summary); return
    how = cfg.get('od_copy', 'copy'); mark = cfg.get('od_mark', True) and how == 'copy'
    log, lw = action_log(REP, 'Logs-OneDrive.csv', ['result', 'from', 'to', 'time', 'error'])
    emit(type='phase', name='Copying to OneDrive' if how == 'copy' else 'Preparing ToCopy', total=tocopy)
    n = copied = failed = 0
    for folder, (kind, target, missing) in sorted(res.items()):
        ok = True
        for i in missing:
            n += 1; cur = os.path.join(OUT, renames.get(folder, folder), os.path.basename(i['out']))
            dst = os.path.join(OD if how == 'copy' else os.path.join(DST, 'ToCopy'), target, os.path.basename(i['out']))
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(cur, 'rb') as s, open(dst, 'xb') as d: shutil.copyfileobj(s, d, 8 << 20)     # 'x' = never overwrite
                shutil.copystat(cur, dst)
                if os.path.getsize(dst) != os.path.getsize(cur): raise Exception('size differs after copy')
                copied += 1; lw.writerow(['copied', cur, dst, time.strftime('%F %T')])
            except FileExistsError: lw.writerow(['already there, not replaced', cur, dst, time.strftime('%F %T')])
            except Exception as ex: ok = False; failed += 1; lw.writerow(['FAILED', cur, dst, time.strftime('%F %T'), str(ex)])
            emit(type='progress', done=n, total=tocopy)
        if mark and kind in ('same', 'sync') and ok:
            pre = 'Same-' if kind == 'same' else 'Synced-'; cur = renames.get(folder, folder)
            if not cur.startswith(PFX) and not os.path.exists(os.path.join(OUT, pre + folder)):
                os.rename(os.path.join(OUT, cur), os.path.join(OUT, pre + folder)); renames[folder] = pre + folder
                lw.writerow(['rename', cur, pre + folder, time.strftime('%F %T')])
    for i in st['items']:
        if i.get('copied'):
            f = i['out'].split('/')[0]
            if f in renames: i['out_now'] = renames[f] + i['out'][len(f):]
    st['done']['onedrive'] = failed == 0; save_state(REP, st)
    summary.update(copied=copied, failed=failed); emit(**summary)

# ============================ review ============================
def review(cfg, RUN):
    SRC, DST, REP, OUT = paths(cfg); st = need_state(REP, 'review', cfg)
    if not st: return
    renames = st.get('renames', {})
    left = [i for i in st['items'] if i.get('copied') and ispf(i['out'].split('/')[0])]
    groups = collections.defaultdict(list)
    for i in left:
        n = os.path.basename(i['out']); m = FULL.search(n) or DATEONLY.search(n)
        if m: day = f'{m.group(1)}-{m.group(2)}-{m.group(3)}'
        else:
            f = i['out'].split('/')[0]; p = os.path.join(OUT, renames.get(f, f), n)
            d = exif_date(p) if n.lower().endswith(('.jpg', '.jpeg')) else mp4_date(p) if n.lower().endswith(VIDEO_TAGS) else None
            day = d.strftime('%Y-%m-%d') if d else 'no date'
        groups[day].append(i)
    if RUN and cfg.get('review_map'):
        log, lw = action_log(REP, 'Logs-Review.csv', ['result', 'from', 'to', 'time']); moved = 0
        for day, name in cfg['review_map'].items():
            name = name.strip().replace('/', '-')
            if not name or day not in groups: continue
            for i in groups[day]:
                f = i['out'].split('/')[0]; cur = os.path.join(OUT, renames.get(f, f), os.path.basename(i['out']))
                dst = os.path.join(OUT, name, os.path.basename(i['out']))
                if os.path.exists(dst): lw.writerow(['skipped (name taken)', cur, dst, time.strftime('%F %T')]); continue
                os.makedirs(os.path.dirname(dst), exist_ok=True); os.rename(cur, dst)
                i['out'] = f'{name}/{os.path.basename(dst)}'; i.pop('out_now', None); moved += 1; lw.writerow(['moved', cur, dst, time.strftime('%F %T')])
        save_state(REP, st); emit(type='summary', step='review', mode='run', moved=moved); return
    out = []
    for day, its in sorted(groups.items()):
        names = [os.path.basename(i['out']) for i in its]
        wa = sum(1 for n in names if re.match(r'^IMG-\d{8}-WA', n, re.I))
        what = 'WhatsApp images' if wa == len(names) else 'photos and videos' if any(i['kind'] == 'video' for i in its) else 'photos'
        out.append(dict(day=day, count=len(its), what=what, folder=its[0]['out'].split('/')[0], sample=names[:3]))
    emit(type='summary', step='review', mode='dry-run', groups=out, files=len(left),
         whatsapp=sum(1 for i in left if re.match(r'^IMG-\d{8}-WA', os.path.basename(i['out']), re.I)))

STEPS = {'plan': plan, 'download': download, 'move': sort, 'sort': sort, 'copy': copy, 'fixdates': fixdates, 'onedrive': onedrive, 'review': review}

if __name__ == '__main__':
    try:
        if len(sys.argv) < 3 or sys.argv[1] not in STEPS:
            emit(type='error', message='usage: engine.py ' + '|'.join(STEPS) + ' config.json [--run]'); sys.exit(2)
        STEPS[sys.argv[1]](json.load(open(sys.argv[2], encoding='utf-8')), '--run' in sys.argv)
    except Exception as ex:
        import traceback; emit(type='error', message=str(ex), detail=traceback.format_exc())
