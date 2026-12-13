import paramiko, sys, os

REPO = r'D:\download\JAVA\Deepseek\deepseek-harness\ICPC-domjudge\build\stack'

FILES = [
    ('qojconsole/qojconsole.py', '/opt/qojconsole/qojconsole.py'),
    ('qojjudge/qojjudge.py', '/opt/qojjudge/qojjudge.py'),
    ('overlay/domserver/webapp/templates/team/base.html.twig',
     None),  # twig overlay - find target below
    ('overlay/domserver/webapp/templates/partials/scoreboard.html.twig',
     None),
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
    c.connect('192.168.100.128', 22, 'accuber', '201018', timeout=12,
              banner_timeout=12, auth_timeout=12)
    sftp = c.open_sftp()

    # locate overlay twig targets
    rc, o, _ = run(c, "printf '201018\\n' | sudo -S find /opt/domjudge/domserver/webapp/templates -name 'base.html.twig' -path '*team*' 2>/dev/null; printf '201018\\n' | sudo -S find /opt/domjudge/domserver/webapp/templates -name 'scoreboard.html.twig' -path '*partials*' 2>/dev/null")
    print('twig targets:', o.strip())
    lines = [l for l in o.strip().splitlines() if l.strip()]
    targets = {}
    for l in lines:
        if '/team/' in l:
            targets['team'] = l
        else:
            targets['scoreboard'] = l

    plan = [
        (os.path.join(REPO, 'qojconsole', 'qojconsole.py'), '/opt/qojconsole/qojconsole.py'),
        (os.path.join(REPO, 'qojjudge', 'qojjudge.py'), '/opt/qojjudge/qojjudge.py'),
    ]
    if 'team' in targets:
        plan.append((os.path.join(REPO, 'overlay', 'domserver', 'webapp',
                                  'templates', 'team', 'base.html.twig'),
                     targets['team']))
    if 'scoreboard' in targets:
        plan.append((os.path.join(REPO, 'overlay', 'domserver', 'webapp',
                                  'templates', 'partials', 'scoreboard.html.twig'),
                     targets['scoreboard']))

    for src, dst in plan:
        rc, o, e = run(c, "sudo -n true 2>/dev/null && echo SUDO_OK || echo SUDO_NEED_PW")
        if 'SUDO_NEED_PW' in o:
            # use sudo -S with password on stdin via cat trick
            rc, o, e = run(c, "printf '201018\\n' | sudo -S true 2>/dev/null && echo PW_OK")
        # backup then write via temp + sudo install
        tmp = '/tmp/_sync_%s' % os.path.basename(src)
        sftp.put(src, tmp)
        rc, o, e = run(c, "printf '201018\\n' | sudo -S bash -c 'cp %s %s.bak-syncred && install -m 644 -o root -g root %s %s && echo INSTALLED' 2>&1 | tail -1" % (dst, dst, tmp, dst))
        print('install:', o.strip()[:120])
        md5, _, _ = run(c, "md5sum %s | cut -d' ' -f1" % dst)
        md5 = str(md5)
        import hashlib
        local = hashlib.md5(open(src, 'rb').read()).hexdigest()
        status = 'OK' if local in md5 else 'MISMATCH'
        print('%s -> %s  %s' % (os.path.basename(src), dst, status))

    # restart services
    rc, o, e = run(c, "printf '201018\\n' | sudo -S bash -c "
                      "'systemctl restart qojconsole qojjudge; "
                      "systemctl is-active qojconsole qojjudge nginx' 2>/dev/null")
    print('services:', o.strip())
    c.close()


if __name__ == '__main__':
    main()
