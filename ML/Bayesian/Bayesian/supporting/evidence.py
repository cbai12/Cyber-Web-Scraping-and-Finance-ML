"""Public-source document collection; candidate extraction only, not verified facts."""
import hashlib, json, re, time
from pathlib import Path
from urllib.parse import urlparse
import requests
from bs4 import BeautifulSoup
PATTERNS={'revenue':r'\b(?:annual revenue|net revenue|total revenue)\b.{0,80}?\$[\d,.]+\s*(?:million|billion)?','employees':r'\b[\d,]+\s+(?:full.time )?employees\b','exposed':r'\b[\d,]+\s+(?:individuals|patients|records|consumers)\b','fine':r'\b(?:penalty|fine|settlement)\b.{0,80}?\$[\d,.]+\s*(?:million|billion)?','regulation':r'\b(?:HIPAA|CCPA|GDPR|NYDFS|BIPA)\b'}
def extract(text):
    return [dict(field=k,quote=m.group(),offset=m.start(),status='unverified_candidate') for k,p in PATTERNS.items() for m in re.finditer(p,text,re.I)]
def collect(urls,out):
    out.mkdir(parents=True,exist_ok=True); results=[]
    for url in urls:
      try:
        if urlparse(url).scheme!='https': raise ValueError('HTTPS required')
        r=requests.get(url,timeout=25,headers={'User-Agent':'Academic cyber loss research contact: researcher'},allow_redirects=False);r.raise_for_status()
        if r.status_code!=200 or 'text/html' not in r.headers.get('Content-Type',''):raise ValueError('Expected HTML 200 response')
        digest=hashlib.sha256(r.content).hexdigest();(out/f'{digest}.html').write_bytes(r.content)
        soup=BeautifulSoup(r.content,'html.parser')
        for tag in soup(['script','style']):tag.decompose()
        text=' '.join(soup.stripped_strings);(out/f'{digest}.txt').write_text(text)
        results.append(dict(url=url,sha256=digest,retrieved_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),candidates=extract(text)))
      except Exception as e:results.append(dict(url=url,error=str(e)))
      time.sleep(1)
    (out/'evidence.json').write_text(json.dumps(results,indent=2))
if __name__=='__main__':
 import argparse
 p=argparse.ArgumentParser();p.add_argument('urls',type=Path);p.add_argument('--out',type=Path,default=Path('evidence'));a=p.parse_args();collect(a.urls.read_text().splitlines(),a.out)
