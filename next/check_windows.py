"""CI only. Temporary Windows credentials and an in-memory loopback SFTP server."""
import paramiko as pm, threading, socket, sys, hashlib, os, subprocess, time, stat
from unittest.mock import patch
listener=socket.socket()
listener.bind(('127.0.0.1',0))
listener.listen()
key=pm.RSAKey.generate(2048)
connections=[]
class Server(pm.ServerInterface):
 def check_auth_password(self,u,p):
  return pm.AUTH_SUCCESSFUL if (u,p)==('test','demo') else pm.AUTH_FAILED
 def check_channel_request(self,kind,chanid):
  return pm.OPEN_SUCCEEDED
 def check_channel_exec_request(self,channel,command):
  # Inspect framing only. Never execute the received shell command.
  import base64
  if b'StrictHostKeyChecking=yes' not in command or b'node04 bash -l -s' not in command:
   return False
  body=base64.b64decode(command.split(b'echo ')[1].split(b' ')[0])
  if b'AF5_EOF' not in body or b'def operate(' not in body:
   return False
  def reply():
   time.sleep(.1)
   channel.sendall(b'AF5|{"ready":true}\n')
   channel.send_exit_status(0)
   channel.close()
  threading.Thread(target=reply,daemon=True).start()
  return True
received = {}
class Sink(pm.SFTPHandle):
 def write(self,offset,data):
  received[offset] = bytes(data)
  return pm.SFTP_OK
class Files(pm.SFTPServerInterface):
 def open(self,path,flags,attr):
  if path.endswith('/结果.txt'):
   import io
   file = pm.SFTPHandle(flags)
   file.readfile = io.BytesIO(b'output')
   return file
  if path != '/demo/AtomFlow/m5-'+'a'*32+'/input.json' or received:
   return pm.SFTP_PERMISSION_DENIED
  return Sink(flags)
 def canonicalize(self,path):return '/home' if path=='.' else path
 def stat(self,path):
  if path.endswith('/input.json') and not received:
   return pm.SFTP_NO_SUCH_FILE
  a=pm.SFTPAttributes()
  a.st_mode=stat.S_IFDIR|0o755
  a.st_size=0
  if path.endswith('/结果.txt'):
   a.st_mode=stat.S_IFREG|0o644
   a.st_size=6
  a.st_atime=a.st_mtime=1700000000
  return a
 lstat=stat
 def list_folder(self,path):
  a=self.stat(path);a.filename='目录' if path=='/home' else 'run'
  return [a]
def serve():
 while True:
  c,_=listener.accept()
  t=pm.Transport(c)
  connections.append(t)
  t.add_server_key(key)
  t.set_subsystem_handler('sftp',pm.SFTPServer,Files)
  t.start_server(server=Server())
threading.Thread(target=serve,daemon=True).start()
from pathlib import Path
from tempfile import TemporaryDirectory
import json, shutil
from observer import bridge

os.environ.pop("PSModulePath", None)
root = Path(__file__).resolve().parents[1]
with TemporaryDirectory() as temp:
    base = Path(temp)
    install = base / 'Portable M7'
    assembly = 'ssh/Posh-SSH/4.0.0/Assembly'
    shutil.copytree(root/'desktop/vendor'/assembly, install/'runtime'/assembly)
    for source in [root/'_hfssh.cs', root/'webui/backend/ps/monitor.sh', bridge.HERE/'query.ps1',bridge.HERE/'worker.py',bridge.HERE/'scan.py']:
        shutil.copyfile(source, base/source.name)
    folder = base/'servers/srv-demo'
    folder.mkdir(parents=True)
    profile = dict(id='srv-demo',host='127.0.0.1',user='test',port=listener.getsockname()[1],rememberPassword=True)
    (base/'servers.json').write_text(json.dumps(dict(servers=[profile])))
    pin = folder/'hostfingerprint.txt'
    pin.write_text(hashlib.sha256(key.asbytes()).digest().hex(':').upper())
    subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',
        "$ErrorActionPreference='Stop'; $s=ConvertTo-SecureString 'demo' -AsPlainText -Force; [PSCredential]::new('test',$s) | Export-Clixml -LiteralPath $env:DEMOFILE"],
        env=dict(os.environ, DEMOFILE=str(folder/'cred.xml')), check=True)
    reader = bridge.ReadSession(bridge.profiles(base)[0],base,install)
    with patch.object(sys,'executable',str(install/'AtomFlow-M7.exe')), patch.dict(os.environ,LOCALAPPDATA=temp), patch.multiple(bridge, PACKED=True,HERE=base):
        assert reader.query('list','/home')[0][:2] == ('D','目录')
        req = reader.request('list','/')
        req.update(op='dispatch',node='node04',job=dict(action='prepare',key='a'*32))
        assert 'AF5|' in bridge.invoke(req)
        data = base/'input.json'
        data.write_bytes(b'{"demo":true}')
        req.update(local=str(data))
        req['job'].update(action='launch',workspace=dict(root='/demo'))
        assert 'AF5|' in bridge.invoke(req)
        assert received == {0:data.read_bytes()}
        try:
            bridge.invoke(req)
        except RuntimeError:
            pass
        else:
            raise AssertionError('overwrote transfer')
        target = base/'output.txt'
        request = dict(req,op='download',workspace={'root':'/demo'},relative='work/结果.txt',
                       key='a'*32,local=str(target))
        assert bridge.invoke(request)=='downloaded'
        assert target.read_bytes()==b'output'
        try:
            bridge.invoke(request)
        except RuntimeError:
            pass
        else:
            raise AssertionError('overwrote local result')
        pin.write_text(':'.join(['00']*32))
        try:
            reader.query('list','/home')
        except RuntimeError:
            print('SFTP passed, mismatched pin rejected')
        else:
            raise AssertionError('wrong key accepted')
