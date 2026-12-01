#!/home/accuber/.qojenv/.venv/bin/python
"""Safe, independent virtual-registration check; never mirrors standings."""
import json
import os
import re
import subprocess
import sys
import time
sys.path.insert(0, '/opt/qojportal')
import qojapi as Q
CFG_PATH = '/etc/qojmirror/config.json'
def load_cfg():
    with open(CFG_PATH, encoding='utf-8') as f:
        return json.load(f)
def save_cfg(cfg):
    tmp = CFG_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CFG_PATH)
def registered(s, cid, name):
    response = Q.get(s, 'https://qoj.ac/contest/%s/registrants' % cid)
    if response.status_code != 200:
        return False
    body = response.text.split('<tbody', 1)
    return len(body) == 2 and bool(re.search(r'data-nickname="%s"' % re.escape(name), body[1], re.I))
def due(cfg):
    if not cfg.get('auto_register') or cfg.get('registered'):
        return False
    try:
        started = time.mktime(time.strptime(cfg['start'], '%Y-%m-%d %H:%M'))
    except (KeyError, ValueError):
        return False
    return started <= time.time() < started + 3600
def main():
    cfg = load_cfg()
    if not due(cfg):
        print('registration not due or already complete')
        return
    session = Q.session()
    cid, name = int(cfg['qoj_cid']), cfg.get('our_team', '')
    if registered(session, cid, name):
        cfg['registered'], cfg['registered_at'] = True, time.strftime('%F %T')
        save_cfg(cfg)
        print('register: already present in QOJ%d registrants' % cid)
        return
    url = cfg['register_url'].format(qoj_cid=cid)
    page = Q.get(session, url)
    token = re.search(r'name="_token"\s+value="([^"]+)"', page.text)
    if page.status_code != 200 or not token:
        raise RuntimeError('registration page unavailable; no POST made')
    response = session.post(url, data={'_token': token.group(1), 'submit-register_vp': 'register_vp'}, allow_redirects=True, timeout=60)
    if not registered(session, cid, name):
        raise RuntimeError('registration POST did not create registrant (HTTP %s)' % response.status_code)
    cfg['registered'], cfg['registered_at'] = True, time.strftime('%F %T')
    save_cfg(cfg)
    workspace = subprocess.run(['/usr/bin/python3', '/opt/qojmirror/mkws.py'], timeout=300)
    if workspace.returncode != 0:
        raise RuntimeError('registered, but workspace creation failed (exit %d)' % workspace.returncode)
    print('register: verified QOJ%d registrant' % cid)
if __name__ == '__main__':
    main()
