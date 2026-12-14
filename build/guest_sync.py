import paramiko, sys, os, hashlib

REPO = r'D:\download\JAVA\Deepseek\deepseek-harness\ICPC-domjudge\build\stack'
HOST = sys.argv[1] if len(sys.argv) > 1 else '192.168.100.128'

FILES = [
    ('qojconsole/qojconsole.py', '/opt/qojconsole/qojconsole.py'),
    ('qojjudge/qojjudge.py', '/opt/qojjudge/qojjudge.py'),
    ('etc/icpc-version', '/etc/icpc-version'),
]


def run(c, cmd, timeout=60):
    _, out, err = c.exec_command(cmd, timeout=timeout)
    o = out.read().decode('utf-8', 'replace')
    e = err.read().decode('utf-8', 'replace')
    rc = out.channel.recv_exit_status()
    return rc, o, e


def main():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, 22, 'accuber', '201018', timeout=12,
              banner_timeout=12, auth_timeout=12)
    sftp = c.open_sftp()

    rc, o, _ = run(c, "printf '201018\\n' | sudo -S find /opt/domjudge/domserver/webapp/templates -name 'base.html.twig' -path '*team*' 2>/dev/null; printf '201018\\n' | sudo -S find /opt/domjudge/domserver/webapp/templates -name 'scoreboard.html.twig' -path '*partials*' 2>/dev/null", 40)
    lines = [l for l in o.strip().splitlines() if l.strip()]
    targets = {}
    for l in lines:
        if '/team/' in l:
            targets['team'] = l
        else:
            targets['scoreboard'] = l
    print('twig targets:', targets)

    plan = [(os.path.join(REPO, a.replace('/', os.sep)), b) for a, b in FILES]
    if 'team' in targets:
        plan.append((os.path.join(REPO, 'overlay', 'domserver', 'webapp',
                                  'templates', 'team', 'base.html.twig'),
                     targets['team']))
    if 'scoreboard' in targets:
        plan.append((os.path.join(REPO, 'overlay', 'domserver', 'webapp',
                                  'templates', 'partials', 'scoreboard.html.twig'),
                     targets['scoreboard']))

    ok = True
    for src, dst in plan:
        tmp = '/tmp/_sync_%s' % os.path.basename(src)
        sftp.put(src, tmp)
        run(c, "printf '201018\\n' | sudo -S bash -c 'cp %s %s.bak-syncred 2>/dev/null; install -m 644 -o root -g root %s %s' 2>/dev/null" % (dst, dst, tmp, dst), 40)
        _, mdo, _ = run(c, "md5sum %s | cut -d' ' -f1" % dst, 20)
        local = hashlib.md5(open(src, 'rb').read()).hexdigest()
        match = local in mdo
        ok = ok and match
        print('%s -> %s  %s' % (os.path.basename(src), dst, 'OK' if match else 'MISMATCH remote=' + mdo.strip()))

    # clear twig cache so templates recompile
    run(c, "printf '201018\\n' | sudo -S bash -c 'cd /opt/domjudge/domserver/webapp && php bin/console cache:clear --env=prod 2>&1 | tail -1'", 120)
    rc, o, e = run(c, "printf '201018\\n' | sudo -S bash -c 'systemctl restart qojconsole qojjudge; sleep 2; systemctl is-active qojconsole qojjudge nginx' 2>/dev/null", 60)
    print('services:', o.strip())
    print('ALL OK' if ok else 'SOME MISMATCH')
    c.close()


if __name__ == '__main__':
    main()
