import os, json, re, unicodedata, urllib.request, urllib.parse, time
from pathlib import Path
from datetime import datetime, timezone
from difflib import SequenceMatcher

ORCID = '0000-0002-5699-0758'
FIELDS = 'id,doi,title,publication_year,authorships'

def get(url, params=None):
    try:
        with urllib.request.urlopen(url + ('?' + urllib.parse.urlencode(params) if params else ''), timeout=45) as r:
            data = json.load(r)
        if 'error' in data: raise ValueError('API error')
        return data
    except Exception:
        raise RuntimeError('Request failed at ' + urllib.parse.urlsplit(url).hostname) from None

def norm(s):
    return ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKD', s or '').casefold(), flags=re.UNICODE))

def own(a):
    return (a.get('orcid') or '').endswith(ORCID) or norm(a.get('display_name')) == 'sanjoy roy'

def main():
    config = Path('assets/profile-config.js').read_text(encoding='utf-8')
    m = re.search(r"\bscholar\s*:\s*['\"]([^'\"]+)['\"]", config)
    if not m: raise RuntimeError('Missing Scholar URL')
    profile = urllib.parse.urlsplit(m[1]); author = urllib.parse.parse_qs(profile.query).get('user',[''])[0]
    if profile.hostname != 'scholar.google.com' or not re.fullmatch(r'[\w-]+', author): raise RuntimeError('Invalid Scholar URL')
    sk, ok = os.environ['SERPAPI_API_KEY'], os.environ['OPENALEX_API_KEY']
    if not sk or not ok: raise RuntimeError('Missing API secret')
    papers, seen = [], set()
    for start in range(0, 5000, 100):
        data = get('https://serpapi.com/search.json', dict(engine='google_scholar_author', author_id=author, api_key=sk, hl='en', start=start, num=100))
        if 'articles' not in data: raise RuntimeError('Scholar articles missing')
        batch = data['articles']; new = 0
        for p in batch:
            ident = p.get('citation_id') or (norm(p.get('title')), str(p.get('year')))
            if ident not in seen: seen.add(ident); papers.append(p); new += 1
        if not batch or len(batch)<100 and not data.get('serpapi_pagination',{}).get('next'): break
        if not new: raise RuntimeError('Scholar pagination repeated')
    else: raise RuntimeError('Scholar pagination safety limit reached')
    if not papers: raise RuntimeError('No Scholar publications; preserving previous data')
    review, people, matched, used = [], {}, [], set()
    for p in papers:
        title = p.get('title') or ''; year = str(p.get('year') or '')
        if not title: review.append(dict(title=title,reason='Missing title')); continue
        candidates = get('https://api.openalex.org/works', dict(search=title, per_page=10, select=FIELDS, api_key=ok)).get('results',[])
        valid = []
        for w in candidates:
            score = SequenceMatcher(None,norm(title),norm(w.get('title'))).ratio()
            authors = w.get('authorships') or []
            if score >= .96 and (not year.isdigit() or abs(int(year)-int(w.get('publication_year') or 0))<=1) and any(own(x.get('author') or {}) for x in authors):
                valid.append(w)
        if len(valid)!=1:
            review.append(dict(title=title,year=year,reason='No unique high-confidence match',candidates=[dict(id=w.get('id'),title=w.get('title')) for w in candidates[:3]])); continue
        w=valid[0]
        if w['id'] in used: continue
        used.add(w['id']); matched.append(dict(title=title,year=year,doi=w.get('doi'),openalex_id=w['id']))
        for x in w['authorships']:
            a=x.get('author') or {}; aid=a.get('id')
            if own(a): continue
            if not aid: review.append(dict(title=title,name=a.get('display_name'),reason='Missing author ID')); continue
            institutions=x.get('institutions') or []
            countries={c for c in (x.get('countries') or []) if isinstance(c,str) and re.fullmatch('[A-Z]{2}',c)} | {i['country_code'] for i in institutions if re.fullmatch('[A-Z]{2}',i.get('country_code') or '')}
            if not countries: review.append(dict(title=title,name=a.get('display_name'),reason='Missing affiliation country',raw_affiliations=x.get('raw_affiliation_strings',[]))); continue
            for c in countries:
                person=people.setdefault((aid,c),dict(author_id=aid,name=a.get('display_name'),country_code=c,institutions=set(),papers=set()))
                person['institutions'].update(i['display_name'] for i in institutions if i.get('country_code')==c and i.get('display_name')); person['papers'].add(w['id'])
    if not matched or not people: raise RuntimeError('No usable affiliation records; preserving previous data')
    groups={}
    for (_,c),v in people.items():
        v['institutions']=sorted(v['institutions']); v['papers']=sorted(v['papers']); groups.setdefault(c,[]).append(v)
    output=dict(updated_at=datetime.now(timezone.utc).isoformat(),source='Google Scholar via SerpApi; OpenAlex publication authorships',scholar_publications=len(papers),matched_publications=len(matched),unique_collaborators=len({a for a,c in people}),countries=[dict(country_code=c,count=len(v),collaborators=sorted(v,key=lambda x:x['name'] or '')) for c,v in sorted(groups.items())],publications=matched)
    Path('assets').mkdir(exist_ok=True)
    for name,data in [('collaborators.json',output),('collaborators-review.json',review)]:
        Path('assets',name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(f"Matched {len(matched)} of {len(papers)} Scholar entries; {output['unique_collaborators']} unique mapped collaborators; {len(review)} review items")

if __name__=='__main__': main()
