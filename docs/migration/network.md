# Network backup and restore

**Scope** · Preserve the controller PC's two Ethernet connections across the Debian reinstall. Leave the Mesa address, EEPROM, firmware and wiring unchanged. Perform this work locally with LinuxCNC stopped and machine motion inhibited.

## Phase 1 · Collect both profiles

Use the updated capture script from this revision. Run it as the operator from a local terminal using [phase 1.1](procedure.md). It needs NetworkManager, nmcli, ip and permission to run sudo for individual file reads. The script works from saved profiles even if the Mesa link is down. A missing or disconnected physical adapter still needs investigation. Check for ethtool and tc before starting.

**Private archive.** Raw keyfiles may contain credentials. Use encrypted storage restricted to the operator. The script sets umask 077, which some removable filesystems ignore. Keep the tarball, extracted copies and detailed inventory out of Git, shared logs and PRs. Record only verification outcomes and approved identifiers in the handoff.

| Under network/ | What to verify |
|---|---|
| profile-map.tsv | UUID, IPv4 method and original path for every visible wired profile, including inactive ones. Check the saved profile list against NetworkManager. |
| keyfiles/ and SHA256SUMS | Original bytes and filenames from /etc/NetworkManager/system-connections/. The script checks for a matching UUID. Wi-Fi, VPN and unmanaged network files are outside this capture. |
| profiles/UUID.txt | Human-readable nmcli output. Check the connection name, autoconnect, interface or MAC binding, IPv4 method, prefix, routes, gateway, DNS and IPv6 method. |
| ports/DEVICE.txt | Device status, current MAC, driver, permanent address where available, offload settings, queue discipline and threaded NAPI flag. |
| addresses.txt, routes.txt, receive-threads.txt | Active addresses and routes, plus IRQ and NAPI scheduling evidence at capture time. An idle interface may have no route or thread. |

A failed required network check preserves the other evidence when packaging succeeds. The script adds `-INCOMPLETE.tar.gz` to the archive name, attempts to include `evidence/NETWORK-CAPTURE-FAILED.txt`, prints an error and exits 1. Any such signal blocks reinstall. Fix the cause and run capture again. Require exit 0 and independent verification of the new archive. Investigate denied reads, unsupported file paths, UUID discrepancies, missing DHCP or Mesa profiles and incomplete port records. If the saved address has changed from the survey, reconcile the change before updating expectations. Do not change a working connection to satisfy the script. Optional diagnostic failures appear as warnings. Resolve missing evidence separately.

## Verify the off-machine copy before wiping

Compare the external archive's SHA-256 with the digest printed at capture. Extract into a new private directory. From the extracted network/ directory on the original PC, run the following read-only comparisons while the source profiles are unchanged.

~~~bash
(
    set -e
    test ! -e ../evidence/NETWORK-CAPTURE-FAILED.txt
    sha256sum -c SHA256SUMS
    for saved in keyfiles/*; do
        sudo cmp -- "$saved" "/etc/NetworkManager/system-connections/${saved##*/}"
    done
    nmcli -f NAME,UUID,TYPE,DEVICE,FILENAME connection show
    ip -br link
)
~~~

Require a zero exit status. Match the wired UUIDs to profile-map.tsv and the NICs to the two physical ports. Record the port-to-role mapping while the cables and labels are identifiable. Resolve any difference between active state and saved settings. A hash check alone cannot identify a missing profile.

| Role | Survey baseline to reconcile against the new capture |
|---|---|
| Mesa | MESA 7i96s on enp1s0, host 192.168.1.1/24, no gateway, IPv6 ignored, autoconnect. The 7i96s is 192.168.1.121. |
| Shop LAN | Internent via Ethernet on enp2s0, DHCP. Preserve the actual profile name. The old leased address is not a static setting. |

## Phase 3.3 · Restore the host

1. Keep a local console available. Compare the new NIC identities with the saved permanent MACs and physical labels. Review current profiles and save any new installer-created settings separately. Resolve duplicate autoconnect candidates before activating a connection.
2. Review each saved Ethernet file for interface names, MAC bindings, routes and external dependencies. If bindings changed, reconcile a separate working copy or recreate that profile in NetworkManager from the inventory. Retain the verified originals untouched. The tuning script expects enp1s0 for Mesa.
3. For an unchanged profile, set KEYFILE to the absolute path of one verified file. Use the following only with an unused destination filename and UUID. Review each profile separately. The on-disk copy must belong to root with mode 0600. Reloading profiles does not prove which settings are active.

~~~bash
(
    set -e
    : "${KEYFILE:?Select a reviewed wired keyfile}"
    target="/etc/NetworkManager/system-connections/${KEYFILE##*/}"
    sudo test ! -e "$target"
    sudo test ! -L "$target"
    sudo install -o root -g root -m 0600 -- "$KEYFILE" "$target"
    sudo nmcli connection load "$target"
)
~~~

4. From the local console, select each reviewed profile by UUID on its matched NIC. Check the intended autoconnect behavior after reboot. Keep the dedicated Mesa segment separate from the shop default route.

~~~bash
nmcli -f NAME,UUID,TYPE,DEVICE connection show --active
ip -br address
ip route get 192.168.1.121
ip route show default
~~~

Expect the Mesa route to use the identified dedicated port and source 192.168.1.1. Only the shop NIC should supply the default route. Stop if names, roles or routes differ unexpectedly. Once the tuning service has been reviewed, compare its observed queue discipline, driver, threaded NAPI and thread priorities with the capture. Record differences for review. No board writes or motion are part of this procedure.

References include the [NetworkManager keyfile documentation](https://networkmanager.dev/docs/api/latest/nm-settings-keyfile.html) and [Debian nmcli manual](https://manpages.debian.org/bookworm/network-manager/nmcli.1.en.html).
