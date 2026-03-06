#!/usr/bin/env python3

## QUICK AND DIRTY LDAP REPLICATION CHECKER
## Leo Green <leo@unixjerk.org>
##
## I wrote this because our ldap implementation had no reliable
## way of checking if replication was ACTUALLY WORKING or not.
## this requires certificate based auth for a useless user to change
## its own password, and then check the other servers to insure that
## the change has replicated.
##
## its left as an exercise to the end user to secure the sacrificial account.


import sys
import ldap
import time
import dns.resolver
import argparse
from collections import defaultdict

### USER SERVICABLE BITS START HERE

## REPLACE THE LOCATION OF YOUR PEM AND KEY HERE
LDAP_CERT = "LOCATION.pem"
LDAP_KEY = "LOCATION.key"

## Apply your baseDN and filters here.
BASE_DN = "ou=People,dc=example,dc=com"
## User authorized to change its own password...
FILTER = "(uid=TESTUSER)"
## If you have a different attribute to check, change it here.
ATTR = ["pwdUpdateTime"]

## Default prefix to check for SRV records.
DEFAULT_PREFIX = "example.com"
# Any additional servers that don't show up in SRV records.
# for these to be appled, you MUST select --additional-servers option.
DEFAULT_ADDITIONAL_SERVERS = [
    "AWSldap1.example.com",
    "AZUREldap2.example.com",
]

### END OF USER SERVICIBLE BITS

def get_ldap_hosts(prefix):
    """Resolve LDAP servers from DNS SRV records."""
    srv_record = f"_ldap._tcp.{prefix}"

    resolver = dns.resolver

    try:
        if hasattr(resolver, "resolve"):
            answers = resolver.resolve(srv_record, "SRV")
        else:
            answers = resolver.query(srv_record, "SRV")

    except dns.resolver.NXDOMAIN:
        sys.exit(f"ERROR: DNS name does not exist: {srv_record}")

    except dns.resolver.NoAnswer:
        sys.exit(f"ERROR: Domain exists but has no SRV records: {srv_record}")

    except dns.resolver.Timeout:
        sys.exit(f"ERROR: DNS query timed out while resolving {srv_record}")

    except dns.resolver.NoNameservers:
        sys.exit(f"ERROR: No usable DNS nameservers while resolving {srv_record}")

    hosts = []

    records = []
    for r in answers:
        records.append((r.priority, r.weight, str(r.target).rstrip(".")))

    records.sort()

    for _, _, host in records:
        hosts.append(host)

    if not hosts:
        sys.exit(f"ERROR: SRV lookup returned no hosts for {srv_record}")

    return hosts

def ldap_connect(host):
    uri = f"ldap://{host}"

    ldap.set_option(ldap.OPT_X_TLS_CERTFILE, LDAP_CERT)
    ldap.set_option(ldap.OPT_X_TLS_KEYFILE, LDAP_KEY)
    ldap.set_option(ldap.OPT_X_TLS_REQUIRE_CERT, ldap.OPT_X_TLS_DEMAND)

    conn = ldap.initialize(uri)
    conn.set_option(ldap.OPT_PROTOCOL_VERSION, 3)

    conn.start_tls_s()

    auth = ldap.sasl.external()
    conn.sasl_interactive_bind_s("", auth)

    return conn

def sleep_for_replication(seconds=10):
    print(f"sleeping for {seconds} seconds to allow replication:")

    for _ in range(seconds):
        time.sleep(1)
        print(".", end="", flush=True)

    print()

def set_test_password(master_host):
    print("Setting test service account password now...")

    conn = ldap_connect(master_host)

    result = conn.search_s(BASE_DN, ldap.SCOPE_SUBTREE, FILTER, ["dn"])
    if not result:
        raise RuntimeError("svc_test account not found")

    dn = result[0][0]

    conn.passwd_s(dn, None, None)
    conn.unbind()

def analyze(results):
    timestamps = defaultdict(list)

    for host, ts in results:
        timestamps[ts].append(host)

    # print only unique timestamps
    for ts in timestamps:
        print(f"pwdUpdateTime: {ts}")

    if len(timestamps) == 1:
       print("Replication looks good!")


    if len(timestamps) > 1:
        print("Replication mismatch detected:")
        for ts, hosts in timestamps.items():
            print(f"{ts}: {', '.join(hosts)}")
    sys.exit(1)

def check_replication_for_servers(servers):
    """Return (host, timestamp) tuples for each server."""
    results = []

    print(f"Checking replication for {len(servers)} servers")

    for host in servers:
        print(".", end="", flush=True)

        conn = ldap_connect(host)

        res = conn.search_s(BASE_DN, ldap.SCOPE_SUBTREE, FILTER, ATTR)

        if res:
            attrs = res[0][1]
            ts = attrs.get("pwdUpdateTime", [b"UNKNOWN"])[0].decode()
        else:
            ts = "NOTFOUND"

        results.append((host, ts))

        conn.unbind()

    print("\n")

    return results

def add_additional_servers(hosts, arg_value):
    if arg_value is None:
        return hosts

    if arg_value == "__DEFAULT__":
        extras = DEFAULT_ADDITIONAL_SERVERS
    else:
        extras = [h.strip() for h in arg_value.split(",") if h.strip()]

    print("Adding additional servers:")
    for h in extras:
        print(" ", h)

    return hosts + extras

def main():

    parser = argparse.ArgumentParser(description="LDAP replication checker")

    parser.add_argument(
        "--prefix",
        default=DEFAULT_PREFIX,
        help="Domain prefix for SRV lookup"
    )

    parser.add_argument(
        "--servers",
        help="Comma-separated list of LDAP servers (skip SRV lookup)"
    )
 
    parser.add_argument(
    "--additional-servers",
    nargs="?",
    const="__DEFAULT__",
    help="Add extra LDAP servers. If no value is supplied, use built-in defaults. "
         "If a comma-separated list is supplied, it replaces the defaults."
)

    args = parser.parse_args()

    # Decide host list source
    if args.servers:
        hosts = [h.strip() for h in args.servers.split(",") if h.strip()]

        print("Using manually supplied server list:")
        for h in hosts:
            print(" ", h)

    else:
        print(f"Resolving SRV records for _ldap._tcp.{args.prefix}")

        hosts = get_ldap_hosts(args.prefix)
        hosts = add_additional_servers(hosts, args.additional_servers)

        if args.additional_servers:
            print("LDAP servers discovered via SRV (with additional servers):")
        else:
            print("LDAP servers discovered via SRV (no additional servers):")

        for h in hosts:
            print(" ", h)

    # continue normal workflow
    set_test_password(hosts[0])

    sleep_for_replication()

    results = check_replication_for_servers(hosts)

    analyze(results)

if __name__ == "__main__":
    main()

