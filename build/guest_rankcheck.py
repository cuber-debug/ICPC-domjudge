import paramiko, re, time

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

o, _ = run("cat /etc/icpc-version", 10)
print('version file:', o.strip())
o, _ = run("curl -s http://127.0.0.1:8090/ -o /dev/null -w '%{http_code}'", 20)
print('console relay:', o.strip())
o, _ = run("curl -s 'http://127.0.0.1/qoj-json/pulse.json?cid=28'", 20)
print('pulse cid28:', o.strip()[:120])
time.sleep(1.2)
o, _ = run("curl -s 'http://127.0.0.1/qoj-json/pulse.json?cid=28'", 20)
print('pulse again :', o.strip()[:120])
o, _ = run("curl -s http://127.0.0.1/public -o /tmp/psb.html -w '%{http_code}'", 30)
print('public page:', o.strip())
o, _ = run("grep -c 'pending ? 1500' /tmp/psb.html", 10)
print('cadence:', o.strip())
