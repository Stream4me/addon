# -*- coding: utf-8 -*-
# --------------------------------------------------------------------------------
# Proxy locale che esce solo in IPv4, usato da FlareSolverr
# --------------------------------------------------------------------------------
# Il cookie cf_clearance e legato all'indirizzo IP del client. Se il Chromium di
# FlareSolverr esce in IPv6 mentre Kodi (che risolve solo i record A) esce in
# IPv4, Cloudflare rifiuta il cookie. Facendo passare FlareSolverr da questo
# proxy, il cookie viene emesso per lo stesso IPv4 pubblico usato da Kodi.
# Il traffico HTTPS e un tunnel CONNECT: resta cifrato e con l'impronta TLS di Chromium.

import socket
import threading

from platformcode import config, logger

_server = None
_port = 0
_lock = threading.Lock()
_stopped = threading.Event()
received = 0   # collegamenti arrivati: se resta 0 il browser di FlareSolverr non riesce a raggiungere Kodi
_open = set()  # collegamenti aperti, da chiudere quando lo script finisce


def _is_private(addr):
    a = addr.split("%")[0]
    if a.startswith("::ffff:"):
        a = a[7:]
    return (a in ("127.0.0.1", "::1") or a.startswith("10.") or a.startswith("192.168.")
            or a.startswith("169.254.") or a.startswith("fe80") or a.startswith("fc")
            or a.startswith("fd")
            or (a.startswith("172.") and 16 <= int((a.split(".") + ["0", "0"])[1] or 0) <= 31))


def _doh_ip(host):
    # lo stesso DNS cifrato usato da Kodi: con il DNS del provider alcuni siti rispondono con la pagina di blocco
    try:
        if config.get_setting("resolver_dns"):
            from core import resolverdns
            ip = resolverdns.resolve(host)
            if ip and ":" not in ip and not ip.startswith("["):
                return ip
    except Exception:
        pass
    return None


def _connect(host, port):
    ip = _doh_ip(host)
    if ip:
        host = ip
    infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    if not infos:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    fam, typ, proto, _, sa = infos[0]
    s = socket.socket(fam, typ, proto)
    s.settimeout(15)
    s.connect(sa)
    s.settimeout(None)
    return s


def _read_head(sock):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
        if len(data) > 65536:
            break
    return data


def _copy(src, dst):
    try:
        while True:
            buf = src.recv(16384)
            if not buf:
                break
            dst.sendall(buf)
    except Exception:
        pass
    try:
        dst.shutdown(socket.SHUT_WR)
    except Exception:
        pass


def _handle(client):
    up = None
    _open.add(client)
    try:
        data = _read_head(client)
        if not data:
            return
        head, _, extra = data.partition(b"\r\n\r\n")
        lines = head.decode("iso-8859-1").split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) < 3:
            return
        if parts[0].upper() == "CONNECT":
            hp = parts[1]
            host, _, port = hp.rpartition(":")
            up = _connect(host.strip("[]"), int(port or 443))
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            if extra:
                up.sendall(extra)
        else:
            url = parts[1]
            if not url.lower().startswith("http://"):
                return
            rest = url[7:]
            hp, slash, path = rest.partition("/")
            path = "/" + path
            host, _, port = hp.partition(":")
            up = _connect(host, int(port or 80))
            lines[0] = "%s %s %s" % (parts[0], path, parts[2])
            lines = [l for l in lines if not l.lower().startswith("proxy-connection")]
            up.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("iso-8859-1") + extra)
        _open.add(up)
        t = threading.Thread(target=_copy, args=(up, client))
        t.daemon = True
        t.start()
        _copy(client, up)
        t.join(2)
    except Exception as e:
        logger.info("S4Me: proxy IPv4, connessione chiusa: %s" % e)
    finally:
        for s in (up, client):
            try:
                if s:
                    _open.discard(s)
                    s.close()
            except Exception:
                pass


def _accept_loop(srv):
    global received
    # attesa a tempo: fermo senza limite su accept() il thread non finirebbe mai e bloccherebbe Kodi in chiusura
    srv.settimeout(1)
    while not _stopped.is_set():
        try:
            c, addr = srv.accept()
        except socket.timeout:
            continue
        except Exception:
            return
        if not _is_private(addr[0]):
            c.close()
            continue
        received += 1
        t = threading.Thread(target=_handle, args=(c,))
        t.daemon = True
        t.start()


def start():
    """Avvia il proxy (una sola volta per processo). Ritorna la porta, 0 se non parte."""
    global _server, _port
    with _lock:
        if _stopped.is_set():
            return 0
        if _server:
            return _port
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("0.0.0.0", 0))
            srv.listen(50)
        except Exception as e:
            logger.error("S4Me: proxy IPv4, avvio fallito: %s" % e)
            return 0
        _server = srv
        _port = srv.getsockname()[1]
        t = threading.Thread(target=_accept_loop, args=(srv,))
        t.daemon = True
        t.start()
        logger.info("S4Me: proxy IPv4 per FlareSolverr in ascolto sulla porta %d" % _port)
        return _port


def stop():
    """Script finito: chiude il proxy e i collegamenti rimasti aperti."""
    global _server
    _stopped.set()
    with _lock:
        server, _server = _server, None
    for s in [server] + list(_open):
        try:
            if s is not server:
                s.shutdown(socket.SHUT_RDWR)  # sveglia chi sta ancora leggendo
            s.close()
        except Exception:
            pass


def lan_ip():
    """Indirizzo LAN di questo dispositivo, raggiungibile anche da Docker o da un altro PC."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def proxy_url(same_pc=False):
    """same_pc: FlareSolverr e un programma di questo PC. Si passa da 127.0.0.1, che i firewall di solito non bloccano."""
    port = start()
    if not port:
        return None
    return "http://%s:%d" % ("127.0.0.1" if same_pc else lan_ip(), port)
