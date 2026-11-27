#!/usr/bin/env python3
"""PlantPulse sensor fleet simulator -> AWS IoT Core over MQTT/TLS (mutual X.509).

Examples
  # print readings locally, no AWS needed
  python simulator/simulate.py --sensors 5 --interval 1 --dry-run --duration 5

  # 200 sensors, one reading each every 2 s (100 msg/s), for 10 minutes
  python simulator/simulate.py --sensors 200 --interval 2 --duration 600 \
      --endpoint $(terraform -chdir=infra output -raw iot_endpoint) \
      --cert certs/device.pem.crt --key certs/private.pem.key --ca certs/AmazonRootCA1.pem

AWS IoT Core limits publishes to 100/s *per connection*, so the simulator
shards sensors across as many MQTT connections as the target rate needs.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import signal
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from signals import Sensor, make_fleet, next_reading  # noqa: E402

PER_CONNECTION_MSG_PER_S = 80  # stay safely under the 100/s IoT Core limit


def topic_for(env: str, s: Sensor) -> str:
    return f"plantpulse/{env}/{s.site}/{s.sensor_id}/telemetry"


class Publisher:
    def __init__(self, args, index: int):
        import paho.mqtt.client as mqtt

        self.client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"{args.client_id_prefix}{index}",
            protocol=mqtt.MQTTv311,
        )
        self.client.tls_set(ca_certs=args.ca, certfile=args.cert, keyfile=args.key)
        self.client.max_inflight_messages_set(100)
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)
        self.connected = threading.Event()
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.connect_async(args.endpoint, 8883, keepalive=60)
        self.client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            self.connected.set()
        else:
            print(f"connect failed: {reason_code}", file=sys.stderr)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        self.connected.clear()
        print(f"disconnected ({reason_code}); paho will reconnect", file=sys.stderr)

    def publish(self, topic: str, payload: str) -> None:
        self.client.publish(topic, payload, qos=1)

    def close(self):
        self.client.loop_stop()
        self.client.disconnect()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sensors", type=int, default=50, help="fleet size (50–500 typical)")
    p.add_argument("--sites", type=int, default=3)
    p.add_argument("--interval", type=float, default=5.0, help="seconds between readings per sensor")
    p.add_argument("--duration", type=float, default=0, help="seconds to run; 0 = until Ctrl-C")
    p.add_argument("--fault-rate", type=float, default=0.0005, help="per-reading chance a fault starts")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--env", default="dev")
    p.add_argument("--endpoint", help="IoT Core ATS data endpoint")
    p.add_argument("--cert", default="certs/device.pem.crt")
    p.add_argument("--key", default="certs/private.pem.key")
    p.add_argument("--ca", default="certs/AmazonRootCA1.pem")
    p.add_argument("--client-id-prefix", default="plantpulse-dev-sim-")
    p.add_argument("--dry-run", action="store_true", help="print JSON lines instead of publishing")
    p.add_argument("--malformed-rate", type=float, default=0.0, help="inject bad payloads to test validation")
    args = p.parse_args(argv)

    if not 1 <= args.sensors <= 5000:
        p.error("--sensors must be 1..5000")
    if not args.dry_run and not args.endpoint:
        p.error("--endpoint is required unless --dry-run")

    rate = args.sensors / args.interval
    n_conn = 1 if args.dry_run else max(1, math.ceil(rate / PER_CONNECTION_MSG_PER_S))
    print(
        f"fleet={args.sensors} sensors, {rate:.1f} msg/s, {n_conn} connection(s), env={args.env}",
        file=sys.stderr,
    )

    rng = random.Random(args.seed)
    fleet = make_fleet(args.sensors, args.sites, args.seed)
    pubs = [] if args.dry_run else [Publisher(args, i) for i in range(n_conn)]
    for pub in pubs:
        if not pub.connected.wait(15):
            print("could not connect to IoT Core — check endpoint/certs/policy", file=sys.stderr)
            return 2

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())

    # Stagger sensors evenly across the interval so load is smooth, not bursty.
    start = time.monotonic()
    due = [start + args.interval * i / args.sensors for i in range(args.sensors)]
    sent = 0
    last_report = start
    while not stop.is_set():
        now = time.monotonic()
        if args.duration and now - start >= args.duration:
            break
        for i, s in enumerate(fleet):
            if due[i] > now:
                continue
            due[i] += args.interval
            reading = next_reading(s, int(time.time() * 1000), rng, args.fault_rate)
            if args.malformed_rate and rng.random() < args.malformed_rate:
                reading["temperature_c"] = "not-a-number"
            payload = json.dumps(reading, separators=(",", ":"))
            if args.dry_run:
                print(payload)
            else:
                pubs[i % n_conn].publish(topic_for(args.env, s), payload)
            sent += 1
        if now - last_report >= 10:
            print(f"[{now - start:6.0f}s] published {sent}", file=sys.stderr)
            last_report = now
        time.sleep(min(0.5, max(0.0, min(due) - time.monotonic())))

    for pub in pubs:
        pub.close()
    print(f"done: published {sent} readings", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
