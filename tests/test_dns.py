"""DNS_SERVERS: the Atlas (mongodb+srv) lookup can be sent to DNS servers of your choice.

The last test starts a tiny fake DNS server on this computer and checks that PyMongo really
asks *it* (and gets the Atlas-style answer), not the network's own DNS.
"""
import os
import socket
import sys
import threading

import dns.message
import dns.name
import dns.rdatatype
import dns.resolver
import dns.rrset
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import use_dns_servers  # noqa: E402


@pytest.fixture(autouse=True)
def restore_resolver():
    yield
    dns.resolver.reset_default_resolver()  # undo any override after each test


def test_nothing_changes_when_dns_servers_is_not_set(monkeypatch):
    monkeypatch.delenv("DNS_SERVERS", raising=False)
    before = dns.resolver.get_default_resolver()
    assert use_dns_servers() == []
    assert dns.resolver.get_default_resolver() is before


def test_env_value_is_split_and_applied(monkeypatch):
    monkeypatch.setenv("DNS_SERVERS", " 8.8.8.8 , 1.1.1.1 ")
    assert use_dns_servers() == ["8.8.8.8", "1.1.1.1"]
    assert {"8.8.8.8", "1.1.1.1"} <= set(dns.resolver.get_default_resolver().nameservers)


def test_network_dns_is_asked_first_and_yours_are_only_a_backup():
    system = list(dns.resolver.Resolver(configure=True).nameservers)  # whatever this computer uses
    use_dns_servers(["9.9.9.9"])
    ns = dns.resolver.get_default_resolver().nameservers
    assert ns[: len(system)] == system  # the network's own servers keep first place
    assert ns[-1] == "9.9.9.9"  # ...and ours come after them
    assert ns.count("9.9.9.9") == 1


def test_a_server_already_in_the_list_is_not_added_twice():
    use_dns_servers(["9.9.9.9"])
    use_dns_servers(["9.9.9.9"])  # second call starts again from the system list
    assert dns.resolver.get_default_resolver().nameservers.count("9.9.9.9") == 1


def test_blank_entries_are_ignored(monkeypatch):
    monkeypatch.setenv("DNS_SERVERS", ",,")
    assert use_dns_servers() == []


def _fake_dns_server(sock, seen):
    """Answers the two questions PyMongo asks for an Atlas link: SRV (which servers) and TXT (options)."""
    while True:
        try:
            data, addr = sock.recvfrom(2048)
        except OSError:
            return  # socket closed -> stop
        q = dns.message.from_wire(data)
        question = q.question[0]
        seen.append((str(question.name), dns.rdatatype.to_text(question.rdtype)))
        r = dns.message.make_response(q)
        if question.rdtype == dns.rdatatype.SRV:
            r.answer.append(
                dns.rrset.from_text(
                    question.name, 60, "IN", "SRV",
                    "0 0 27017 shard-00-00.test.example.",
                    "0 0 27017 shard-00-01.test.example.",
                )
            )
        elif question.rdtype == dns.rdatatype.TXT:
            r.answer.append(
                dns.rrset.from_text(question.name, 60, "IN", "TXT", '"authSource=admin&replicaSet=atlas-x"')
            )
        sock.sendto(r.to_wire(), addr)


def test_pymongo_really_asks_the_chosen_dns_server():
    from pymongo.uri_parser import parse_uri

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    seen = []
    threading.Thread(target=_fake_dns_server, args=(sock, seen), daemon=True).start()
    try:
        use_dns_servers(["127.0.0.1"], keep_system=False)  # only the fake server, so the test is exact
        dns.resolver.get_default_resolver().port = sock.getsockname()[1]  # fake server is not on port 53

        parsed = parse_uri("mongodb+srv://user:pw@cluster0.test.example/")
    finally:
        sock.close()

    assert sorted(parsed["nodelist"]) == [("shard-00-00.test.example", 27017), ("shard-00-01.test.example", 27017)]
    assert parsed["options"]["replicaSet"] == "atlas-x"
    asked = {kind for _, kind in seen}
    assert asked == {"SRV", "TXT"}  # both questions went to our server
