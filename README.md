# Eway Solar Micro-Inverter for Home Assistant

Local telemetry from Eway **VN2T06/08/10EU** micro-inverters — sold under a
range of reseller badges (Solarsys and others) and monitored by the **Easy PV**
app from EasyCharging.

Per-panel power, voltage, current and temperature; grid voltage and frequency;
energy today and lifetime; WiFi signal, operating time, error code and whether
the inverter is connected.

## About this fork

This is a maintained continuation of
[Dreadmond/ha-eway-solar](https://github.com/Dreadmond/ha-eway-solar), which
has had no changes since July 2026. Finding the way in and writing the
original integration was Dreadmond's work; please report problems with this
version [here](https://github.com/Tom0092/ha-eway-solar/issues), not there.

What is different from the original:

- **Energy today** and **Energy total** add up all panels. The original reads
  only the first one, so a two-panel inverter shows roughly half its yield.
- Both counters hold their value when the inverter sends a zero at dusk, and
  across a Home Assistant restart. Energy today starts again at midnight.
- Ten minutes after the last message, live readings such as voltage become
  unavailable, instead of showing their last value all night. Power reads 0 W at
  night and becomes unavailable by day, so
  [an outage](#being-told-about-an-outage) does not look like bad weather.
- Several inverters on one broker are each discovered on their own.
- New: energy per panel, a connection sensor, a diagnostics download and a
  German translation.
- Broken messages are ignored, and other devices are not offered as inverters.
  When an energy counter suddenly jumps, the new value only counts once the
  inverter has repeated it, so a single wrong reading does not stay for good.
- "Uptime" is now called "Operating time", because that is what it measures.
  Existing entities keep their IDs.

**The zero at dusk** has been seen on a real two-panel VN2T08EU, and the
protection held: on 31 December 2026 the inverter restarted as the light faded
and its last messages reported 0 Wh for both panels, while Energy today kept its
value. That is one inverter on one evening. If Energy today still drops on
yours, please [send the diagnostics](#reporting-a-problem).

### Switching from the original

The domain and the IDs are the same, so your entities and their history carry
over. How to switch depends on what installed the original.

**Marketplace** (built into Home Assistant since 2026.11). It keeps the original
installed for as long as an inverter is set up, so the inverter has to be
removed and added again:

1. Create a backup, then open the original under Settings → Marketplace and
   choose ⋮ → Uninstall → **Delete and uninstall**.
2. Install this one as described in [step 4](#4-add-the-integration).
3. Restart Home Assistant and add your inverters again, straight away: Home
   Assistant forgets removed entities after 30 days.

Entity IDs, and names you gave the entities, come back when an inverter is
added again. Until then its entities are missing from your dashboards.

**HACS** (before 2026.11):

1. Remove the original repository. HACS warns that the integration is
   configured: choose **Ignore**, do not delete the inverter.
2. Add this one as described in [step 4](#4-add-the-integration), download it
   and restart Home Assistant.

**Copied by hand:** nothing to remove. Install this one as described in
[step 4](#4-add-the-integration) and restart Home Assistant.

> **With two or more panels, Energy total jumps up once** after the switch, by
> the lifetime yield of the panels that were missing. The Energy dashboard
> counts that jump as energy produced in that hour. Correct it under Developer
> Tools → Statistics by adjusting the sum of Energy total for that hour.

## Does this fit my inverter?

If your inverter is monitored by the **Easy PV** app (`com.eway.easy_pv`, by
**EasyCharging**), this is for you — whatever name is printed on the box.

**Model numbers:** `VN2T06EU` (600W), `VN2T08EU` (800W), `VN2T10EU` (1000W),
including suffixed variants such as `VN2T08EU-016212C`. The model and serial are
in the Easy PV app under *Equipment Details*.

**Sold as:** Eway, Solarsys, and various unbranded listings — these 600W/800W/
1000W dual-MPPT **balcony solar microinverters** are resold widely on Amazon and
AliExpress. One example is Amazon UK ASIN `B0H4Z3D1N9` ("Solarsys 800W Solar
Micro Inverter Kit"). If the listing says *WiFi app monitoring*, *IP67*, *dual
MPPT*, and ships with a **BC01** AC connector, it is very likely this family.

**Symptoms that led you here:** no local API, nothing open on any port,
no Modbus, no DTU, and no way to get the data out of the vendor cloud.

Only the 800W model has been tested end to end so far. The others are handled
by the same code path — reports welcome either way.

## Why this exists

These inverters have **no local API**. Not an undocumented one — none at all:
a full TCP scan of all 65,535 ports returns nothing open. They are pure MQTT
clients that connect outbound to the vendor's broker, and the app reads from
the cloud. The manual is explicit about it:

> "After Micro-inverter is connected to the user's router by WiFi, it
> communicates with the server through Internet access, and the background
> server communicates with the user's app."

However, **the inverter does not validate the broker's TLS certificate**. Point
its cloud hostname at a broker you control and it hands over the whole payload,
in plain, self-describing JSON. No reverse engineering required.

## What you have to do first

This integration consumes the telemetry. Getting the inverter to talk to your
broker is a one-off network change.

### 1. A TLS listener on your MQTT broker

The certificate's **CN must be the vendor hostname**:

```
openssl req -x509 -newkey rsa:2048 -keyout key.pem -out cert.pem -days 3650 -nodes \
  -subj "/CN=inverter-mqtt-en.easycharging-tech.com" \
  -addext "subjectAltName=DNS:inverter-mqtt-en.easycharging-tech.com"
```

The inverter logs in with credentials only the vendor knows, so this listener
has to let everyone in. **Limit what they may do there.** Without the access
list below, anyone on your network can control whatever else uses the broker,
Zigbee2MQTT for example, and send the inverter reset or firmware commands.

For Mosquitto, in `mosquitto.conf`:

```
per_listener_settings true

listener 8883
certfile /path/cert.pem
keyfile  /path/key.pem
require_certificate false
allow_anonymous true
acl_file /path/eway.acl
```

and in `eway.acl`:

```
pattern write /+/+/data/post
pattern write /+/+/will/post
pattern read  /+/+/+/get
```

> **`per_listener_settings` changes your other listeners too.** Each one then
> needs its own `allow_anonymous false` and `password_file`, also the one Home
> Assistant uses. Put the line at the top of the file and check that a login
> without a password is refused there.

On other brokers, set up the same rules: clients on this listener may publish
to `/+/+/data/post` and `/+/+/will/post`, subscribe to `/+/+/+/get`, and
nothing else. If your router can do it, let only the inverter reach port 8883.

> **Do not set `cafile`.** On the server side that asks for a *client*
> certificate, and the handshake dies with a bare
> `tlsv1 alert internal error`. This costs everyone an hour exactly once.

### 2. Redirect the vendor hostname to your broker

Override `inverter-mqtt-en.easycharging-tech.com` to your broker's IP:

- **OPNsense / pfSense** — Services → Unbound DNS → Overrides → add a host override
- **Pi-hole** — Local DNS → DNS Records
- **AdGuard Home** — Filters → DNS rewrites
- **OpenWRT** — `/etc/config/dhcp`: `list address '/inverter-mqtt-en.easycharging-tech.com/192.0.2.10'`

### 3. Make the inverter re-resolve

**It caches the resolved IP in RAM and will not look it up again on its own.**
Either power-cycle it, or drop its TCP state at the router
(`pfctl -k <inverter-ip>` on OPNsense/pfSense). It reconnects within seconds.

### 4. Add the integration

Settings → Marketplace → **Add from link** →
`https://github.com/Tom0092/ha-eway-solar`. Open it in the list, install it,
then restart Home Assistant. The Marketplace asks you to connect a GitHub
account first; it needs one for every repository added from a link.

Before Home Assistant 2026.11 this was HACS → ⋮ → Custom repositories, with the
same address and type Integration.

Once the inverter reaches your broker it shows up under Settings → Devices &
Services → **Discovered**; confirm it there. Several inverters on one broker
each turn up on their own.

Settings → Devices & Services → Add Integration → **Eway Solar** works too: it
listens on `/+/+/data/post` and picks up the model and serial itself, skipping
inverters you have already added. If nothing turns up, the inverter is not
reaching your broker — revisit step 3.

## Being told about an outage

At night the inverter is off, so **Connection** reads "Disconnected" every
evening. That alone is no reason for a message. Solar power tells the two apart:
once the sun is more than 5° above the horizon, silence makes it unavailable
instead of 0 W. This automation reports an outage of an hour; put in your own
entity ID:

```yaml
alias: Solar inverter silent
triggers:
  - trigger: state
    entity_id: sensor.eway_vn2t08eu_016212c_solar_power
    to: unavailable
    for: "01:00:00"
actions:
  - action: persistent_notification.create
    data:
      title: Solar inverter
      message: No data for an hour although the sun is up.
```

Panels covered in snow look the same, because the inverter gets its power from
them. The position of the sun comes from the location set in Home Assistant.

## ⚠️ This stops the Easy PV app working

The vendor cloud is the app's only data source, so while the redirect is in
place the app shows nothing. Remove the DNS override to restore it.

Keeping both would need a transparent proxy that also forwards upstream, which
requires the device's MQTT password — mosquitto does not log it, so that needs
a small custom broker. Contributions welcome.

## The payload, for reference

```json
[{"sort":1,"rssi":-64,"inputVoltage":21.9,"InputCurrent":0.28,
  "gridVoltage":239.6,"gridFreq":50.1,"genPower":5.8,"genPowerToDay":3,
  "genPowerTotal":0.003,"temperature":28.9,"errCode":0,"duration":1857},
 {"sort":2, ...}]
```

One object per MPPT channel. `genPower` W, `genPowerToDay` Wh,
`genPowerTotal` kWh, `duration` seconds of operation over the inverter's
life (it does not restart from zero each morning, but falls back by up to an
hour when the inverter restarts). Note `inputVoltage` but
`InputCurrent` — the capitalisation really is inconsistent.

The device also **subscribes** to `info/get`, `ota/get`, `function/get`,
`reset/get`, `property/get` and `ct/get`. Those are command channels and this
integration never writes to them. Publishing to `reset` or `function` blind
could reconfigure or factory-reset your inverter. This is why the broker should
not let just anyone publish, see [step 1](#1-a-tls-listener-on-your-mqtt-broker).

## Reporting a problem

Settings → Devices & Services → Eway Solar → ⋮ → **Download diagnostics**
gives a JSON file with the last ten messages the inverter sent and what the
integration made of them. Attach it to the issue; the serial number is taken
out. The messages survive the inverter going dark for the night, so a download
in the evening still shows what it sent at dusk - as long as Home Assistant
has not restarted in between.

## Security note

The weakness exploited here is in the inverter's firmware, not in Home
Assistant, and it only lets you read your own device on your own network. It is
documented so owners can get their own data out of hardware that otherwise
holds it hostage.

## Licence

MIT, see [LICENSE](LICENSE). Original integration by Matt Redmond
([@Dreadmond](https://github.com/Dreadmond)).
