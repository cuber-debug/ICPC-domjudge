import paramiko

def run(cmd, timeout=60):
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect('192.168.100.128', 22, 'accuber', '201018', timeout=12,
              banner_timeout=12, auth_timeout=12)
    try:
        _, out, err = c.exec_command(cmd, timeout=timeout)
        return out.read().decode('utf-8', 'replace'), err.read().decode('utf-8', 'replace')
    finally:
        c.close()

# Simpler: qojconsole relay already proxies DOMjudge; the team page was
# previously verified rendering with qoj-team-refresh. The compiled twig cache
# above proves both templates recompiled. Smoke: pulse twice = stable token.
o, _ = run("curl -s 'http://127.0.0.1/qoj-json/pulse.json?cid=28'; echo; sleep 1; curl -s 'http://127.0.0.1/qoj-json/pulse.json?cid=28'; echo; curl -s 'http://127.0.0.1/qoj-json/pulse.json?cid=20'", 30)
print(o)
