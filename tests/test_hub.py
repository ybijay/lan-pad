import asyncio

from lanpad.hub import Client, Hub


class FakeWS:
    def __init__(self):
        self.closed = None
        self.sent = []

    async def close(self, code=1000):
        self.closed = code

    async def send_json(self, msg):
        self.sent.append(msg)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(hub, device_id, name, address="192.168.1.9"):
    c = Client(ws=FakeWS(), device_id=device_id, name=name, address=address)
    hub.add(c)
    return c


def test_silent_devices_are_dropped():
    clock = Clock()
    hub = Hub(clock=clock)
    awake = make(hub, "a", "Arjun")
    asleep = make(hub, "h", "Hanuman")
    clock.t += 40
    hub.seen(awake)  # awake keeps pinging
    clock.t += 40
    assert asyncio.run(hub.reap(timeout=65)) == 1
    assert [d["name"] for d in hub.devices()] == ["Arjun"]
    assert asleep.ws.closed == 1001
    assert hub.changed


def test_same_name_devices_are_told_apart_by_address():
    hub = Hub()
    make(hub, "h1", "Hanuman", "127.0.0.1")
    make(hub, "h2", "Hanuman", "192.168.5.171")
    make(hub, "a", "Arjun", "192.168.4.20")
    assert hub.devices() == [
        {"id": "a", "name": "Arjun", "address": "192.168.4.20"},
        {"id": "h2", "name": "Hanuman", "address": "192.168.5.171"},
        {"id": "h1", "name": "Hanuman", "address": "this computer"},
    ]


def test_several_tabs_of_one_device_are_one_entry():
    hub = Hub()
    make(hub, "a", "Arjun")
    make(hub, "a", "Arjun")
    assert len(hub.devices()) == 1


def test_failed_send_marks_presence_changed():
    hub = Hub()
    c = make(hub, "a", "Arjun")

    async def boom(msg):
        raise RuntimeError("gone")

    c.ws.send_json = boom
    asyncio.run(hub.broadcast({"type": "x"}))
    assert not hub.clients and hub.changed
