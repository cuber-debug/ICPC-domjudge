import paramiko, sys

HOST = sys.argv[1] if len(sys.argv) > 1 else '127.0.0.1'
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 18022
try:
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, PORT, 'accuber', '201018', timeout=8,
              banner_timeout=8, auth_timeout=8)
    _, out, _ = c.exec_command('hostname; cat /etc/icpc-version 2>/dev/null; echo ---', 15)
    print(out.read().decode('utf-8', 'replace'))
    c.close()
except Exception as ex:
    print('FAIL:', type(ex).__name__, str(ex)[:200])
