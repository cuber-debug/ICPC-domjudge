import paramiko, sys

def run(cmd, timeout=30):
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect('192.168.100.128', 22, 'accuber', '201018', timeout=12,
              banner_timeout=12, auth_timeout=12)
    try:
        _, out, err = c.exec_command(cmd, timeout=timeout)
        o = out.read().decode('utf-8', 'replace')
        e = err.read().decode('utf-8', 'replace')
        return o, e
    finally:
        c.close()

if __name__ == '__main__':
    cmd = sys.argv[1]
    tmo = float(sys.argv[2]) if len(sys.argv) > 2 else 30.0
    o, e = run(cmd, tmo)
    print(o)
    if e.strip():
        print('[stderr]', e.strip())
