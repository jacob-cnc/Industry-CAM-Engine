# N150 lathe port card

Edit this file on **trixie-deployment** before unplugging anything. The entries below come from the [old survey](https://github.com/jacob-cnc/Mach3-to-LinuxCNC/blob/a88153d7599827435ba825b7ff50a6a2aca1837d/commissioning/pc/lathe-pc-survey.md). Correct them against the live PC. Describe left/right facing the sockets, include a nearby landmark, and label the cables.

| Role | Physical socket / cable | Bookworm | Expected settings | Trixie name |
|---|---|---|---|---|
| Mesa 7i96S | fill in | enp1s0 | PC 192.168.1.1/24, board 192.168.1.121, no gateway or DNS, IPv6 ignored | verify |
| Shop | fill in | enp2s0 | DHCP, default route and DNS | verify |

Confirmed date and any non-sensitive changes to autoconnect, MTU or link settings — fill in.

Public repository. Keep MACs, shop addresses, profile exports, keyfiles, credentials, screenshots and the capture on the private SSD only. Do not unplug a running controller to identify a port.
