# Street Works receiver (optional)

Takes the Department for Transport's **Street Manager** open data, the official register of street works in England, and keeps a small local store of every **gas and electricity** works permit. UK Gas & Power Grid reads that store and shows:

- nearby gas works on the **Gas Works Monitor**, with exact positions and dates. These include independent networks such as GTC, which publish nothing else.
- nearby electricity works on the **Power Cut Monitor**, flagging emergency works and supply-disconnection jobs.

It's optional and a bit involved. You need a machine that's always on, and a public HTTPS address that Street Manager can send updates to. Street Manager covers **England only**.

## How it works

Street Manager doesn't let you download data. It *pushes* every permit change to an address you register, using Amazon SNS. This receiver:

- **listens** on port 8799 at the path `/sns`;
- **verifies** every message's Amazon signature (anything else is refused);
- **confirms** the subscription automatically;
- **keeps** only gas and electricity permits, in their latest state, in `streetworks.db`. Finished works are removed after a week.

The data is published under the Open Government Licence v3.

## Setup

1. **Python 3 with `cryptography`:** `pip3 install cryptography`.
2. **Copy the files** in this folder to `~/Library/Application Support/StreetworksReceiver/`.
3. **Run it permanently.** Edit `com.durosity.streetworks-receiver.plist`: replace `YOURNAME` with your macOS user name and the Python path with yours (`which python3`). Then copy it to `~/Library/LaunchAgents/` and run:
   `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.durosity.streetworks-receiver.plist`
4. **Make it reachable** at a public HTTPS address, e.g. a Cloudflare Tunnel *published application* pointing at `http://localhost:8799` (or `host.docker.internal:8799` if the tunnel runs in Docker). **Don't** put a login (such as Cloudflare Access) in front of it: Street Manager can't log in, and the signature check protects it instead. Test with `curl https://your-host/sns`, which should return "404 not found" from the receiver.
5. **Register** at https://www.manage-roadworks.service.gov.uk/open-data-onboarding. Tick **Permit** only, and give `https://your-host/sns` as the endpoint. DfT approves registrations by hand. The receiver confirms the subscription automatically when their confirmation arrives: look for `subscription confirmed` in `receiver.log`.
6. **In Indigo**, the plugin finds the store at its default location. Change *Street works store* in the plugin settings if you put it elsewhere.

The feed sends *changes*, not a snapshot, so the store fills up over the first days as permits are raised or updated.
