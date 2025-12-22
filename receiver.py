#!/usr/bin/env python3
import os, time, threading, socket

OVS_LOG = "/usr/local/var/log/openvswitch/ovs-vswitchd.log"

# Dinlenecek UDP portlar (senin sınıfların)
PORTS = {
    10020: "VOICE",
    5003:  "VIDEO",
    80:    "BE",
}

BIND_IP = "0.0.0.0"   # istersen "10.0.0.2" yap

def tail_ovs_log():
    """
    OVS loglarını tail eder, sadece [QoS-LAB] satırlarını receiver ekranına basar.
    Çıktı formatını bozmuyoruz -> OVS ne yazıyorsa aynen görürsün.
    """
    if not os.path.exists(OVS_LOG):
        print(f"[ERR] OVS log yok: {OVS_LOG}")
        return

    # Basit tail -F implementasyonu
    with open(OVS_LOG, "r", errors="ignore") as f:
        f.seek(0, os.SEEK_END)  # dosya sonuna git
        while True:
            line = f.readline()
            if not line:
                time.sleep(0.05)
                continue
            if "[QoS-LAB]" in line:
                # OVS formatını aynen bas
                print(line.rstrip("\n"), flush=True)

def udp_listener(port, label):
    """
    UDP alıcı: gelen paketleri gösterir.
    Not: Bu sadece RX gördüğünü ispatlar; queue/ring bilgisi OVS logdan gelecek.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((BIND_IP, port))
    print(f"[RX] Listening UDP {BIND_IP}:{port} ({label})", flush=True)

    rx = 0
    while True:
        data, addr = s.recvfrom(65535)
        rx += 1
        # payloadın ilk kısmını bas (sunumda işe yarar)
        head = data[:60]
        print(f"[RX][{label}] #{rx} bytes={len(data)} from={addr} payload_head={head!r}", flush=True)

def main():
    # 1) OVS log tail thread
    t = threading.Thread(target=tail_ovs_log, daemon=True)
    t.start()

    # 2) UDP listener thread’leri
    for p, lab in PORTS.items():
        th = threading.Thread(target=udp_listener, args=(p, lab), daemon=True)
        th.start()

    # main thread ayakta kalsın
    while True:
        time.sleep(1)

if __name__ == "__main__":
    main()
