"""Run public QA with HTTP mocks and loopback-only Python sockets."""
import os
import socket, runpy
from unittest.mock import patch
os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
os.environ["RAAHI_GPS_ENABLED"] = "0"
orig_connect, orig_ex, orig_dns = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo
def local(addr): return isinstance(addr, tuple) and addr[0] in ('127.0.0.1','::1')
def guarded_connect(self, addr):
    if not local(addr): raise OSError('External sockets blocked for QA')
    return orig_connect(self, addr)
def guarded_ex(self, addr):
    if not local(addr): raise OSError('External sockets blocked for QA')
    return orig_ex(self, addr)
def guarded_dns(host, *args, **kwargs):
    if host not in ('127.0.0.1','::1','localhost',None): raise OSError('External DNS blocked for QA')
    return orig_dns(host,*args,**kwargs)
with patch.object(socket.socket,'connect',guarded_connect), patch.object(socket.socket,'connect_ex',guarded_ex), patch.object(socket,'getaddrinfo',guarded_dns):
    runpy.run_module('scripts.run_qa_no_network',run_name='__main__')
