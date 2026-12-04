"""Conservative pre-publication content check; not a complete secret scanner."""
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
SKIP={'.git','node_modules','.next','__pycache__','bin','obj'}
RULES=[re.compile(r'gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}|sk-proj-[A-Za-z0-9_-]{25,}'),
       re.compile(r'(?i)https?://[^\s/\x22\x27:]+:[^\s/\x22\x27]+@'),
       re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----')]
DENY_EXT={'.db','.sqlite','.sqlite3','.dll','.exe','.pdb','.pfx','.pem','.key','.msix','.zip','.log','.pid','.png','.ico'}
def main():
    findings=[]
    count=0
    for path in ROOT.rglob('*'):
        relative=path.relative_to(ROOT)
        if any(p in SKIP or p.startswith('guanlan-offline-') for p in relative.parts): continue
        if path.is_symlink(): findings.append((relative.as_posix(),0,'symlink')); continue
        if not path.is_file(): continue
        count+=1
        code_route = relative.as_posix() == 'web/src/app/data/page.tsx'
        forbidden_directory = any(p in {'Configuration','runtime','credentials','secrets'} or p == 'data' and not code_route for p in relative.parts)
        if path.suffix.lower() in DENY_EXT or forbidden_directory:
            findings.append((relative.as_posix(),0,'forbidden_artifact'))
        raw=path.read_bytes()
        if len(raw)>5*1024*1024 or b'\0' in raw: findings.append((relative.as_posix(),0,'binary_or_large')); continue
        text=raw.decode('utf-8-sig')
        for rule in RULES:
            for match in rule.finditer(text): findings.append((relative.as_posix(),text.count('\n',0,match.start())+1,'secret_pattern'))
    for path,line,kind in findings: print(f'{path}:{line}: {kind}')
    print(f'public_source_check={"BLOCK" if findings else "PASS"} files={count}')
    return 1 if findings else 0
if __name__=='__main__': sys.exit(main())
