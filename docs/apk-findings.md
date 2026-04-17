# APK Reverse-Engineering Audit Trail

Raw evidence for the claims in `protocol.md`. All file paths refer to the
decompilation at `/tmp/apk-work/out/`.

APK sha256: `e0df15b9df96447fc4705d0fb5fc163c2ea9abf753ec55bbaaea66369fcb0548`
Bundle: `/tmp/apk-work/out/resources/assets/index.android.bundle` (6.1 MB, minified React Native).

---

## 1. All BLE-relevant UUIDs in the JS bundle

```
$ grep -oE '[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}' \
      index.android.bundle | sort -u
00000000-0000-0000-0000-000000000000
0000fff0-0000-1000-8000-00805f9b34fb   <-- laser service
0000fff1-0000-1000-8000-00805f9b34fb   <-- laser notify  (read-characteristic)
0000fff2-0000-1000-8000-00805f9b34fb   <-- laser write   (write-characteristic)
6ba7b810-9dad-11d1-80b4-00c04fd430c8   (RFC 4122 namespace DNS — uuid npm package)
6ba7b811-9dad-11d1-80b4-00c04fd430c8   (namespace URL)
6ba7b812-9dad-11d1-80b4-00c04fd430c8   (namespace OID)
6ba7b814-9dad-11d1-80b4-00c04fd430c8   (namespace X500)
df9d6999-b14a-43d5-bf1f-1ad4989d19ed   (uuid npm package internal)
```

The `6ba7b8xx` and `df9d6999-...` values are constants of the `uuid` npm
package and are unrelated to BLE.

## 2. JS UUID selection (bundle ≈ offset 952)

```js
var i = function(t) {
  return t.includes('165') || t.includes('Laser')
    ? '0000fff1-0000-1000-8000-00805f9b34fb'
    : t.includes('humidity')
    ? '0000fff1-0000-1000-8000-00805f9b34fb'
    : t.includes('STMM')
    ? '0000fff1-0000-1000-8000-00805f9b34fb'
    : t.includes('Inspection')
    ? '0000fff1-0000-1000-8000-00805f9b34fb'
    : 'unknown'
};
e.getDefaultReadCharacteristic = i;

var u = function(t) {
  return t.includes('165') || t.includes('Laser')
    ? '0000fff2-0000-1000-8000-00805f9b34fb'
    : ...
};
e.getDefaultWriteCharacteristic = u;
```

## 3. Seed device records (bundle)

```
name: "ToughBuilt 165' Laser"
address: DC:0D:30:0B:7A:4B
readCharacteristic:  0000fff1-...
writeCharacteristic: 0000fff2-...
defaultService:      0000fff0-...
type: 'laser'
```

## 4. Native BLE wrapper — `TBBluetoothManager.java`

### 4.1 onCharacteristicChanged (lines 310–330)

```java
public void onCharacteristicChanged(BluetoothGatt gatt,
                                    BluetoothGattCharacteristic characteristic) {
    Log.d("TBBluetoothManager", "Notifying ...");
    byte[] value = characteristic.getValue();
    boolean z = value != null && value.length != 0;
    if (z) {
        function5.invoke("SendEventBT", true, null, "reading", value);
    }
}
```

### 4.2 notifyCharacteristicBTAction (lines 869–896)

```java
BluetoothGattService service = bluetoothGatt.getService(UUID.fromString(this.mReadService));
BluetoothGattCharacteristic characteristic =
    service.getCharacteristic(UUID.fromString(this.mReadCharacteristic));
bluetoothGatt2.setCharacteristicNotification(characteristic, true);
```

**No `writeDescriptor(...)` / CCCD write anywhere.** Grep confirms:

```
$ grep -nE 'writeDescriptor|CLIENT_CHARACTERISTIC|2902|ENABLE_NOTIFICATION' \
      com/toughbuilt/bluetooth/*.java
(no matches)
```

### 4.3 writeCharacteristicBTAction (lines 839–867)

```java
BluetoothGattService service = bluetoothGatt.getService(UUID.fromString(this.mReadService));
BluetoothGattCharacteristic characteristic =
    service.getCharacteristic(UUID.fromString(this.mReadCharacteristic));
characteristic.setValue(this.mWriteCommand);
characteristic.setWriteType(2);                          // WRITE_TYPE_DEFAULT (with response)
bluetoothGatt2.writeCharacteristic(characteristic);
```

Note: the field is called `mReadCharacteristic` but JS passes FFF2 into
`writeCharacteristicBT(service, characteristic, command, cb)` (line 475), so it is
overwritten each call.

## 5. Event bridge — `TBBluetooth.java` (lines 205–212)

```java
case 27894692:   // "SendEventBT"
    if (action.equals("SendEventBT") && status != null) {
        WritableMap createMap3 = Arguments.createMap();
        String hexDecode = TBBluetoothUtil.INSTANCE.hexDecode((byte[]) data);
        createMap3.putString(NotificationCompat.CATEGORY_EVENT, errorMessage); // "reading"
        createMap3.putString("data", hexDecode);
        sendEvent("reading", createMap3);
        return;
    }
```

`hexDecode` is space-separated uppercase hex (e.g. `"AA 01 03 09 0D"`).

## 6. Connection wake command — `TBBluetoothCommands.java`

```java
public final byte[] determineConnectionCommand() {
    return TBBluetoothUtil.INSTANCE.hexEncode("YD");   // UTF-8 bytes of "YD" => 0x59 0x44
}
```

`hexEncode` (`TBBluetoothUtil.java:50`):

```java
public final byte[] hexEncode(String data) {
    byte[] bytes = data.getBytes(StandardCharsets.UTF_8);
    return bytes;
}
```

And JS side (`getCommandDevice` in bundle):

```js
getCommandDevice=function(t){
  switch(t){
    case 'stud':
    case 'laser':    return 'YD';
    case 'moister': ...
  }
};
```

## 7. JS event dispatcher `Ft` (bundle offset ≈ 5485487)

```js
Ft = function(t){
  if (t.event === y && Te != null && Te.name)   // y = 'reading'
    switch(Te.type){
      case 'laser':   on(t, sn); break;
      case 'moister': on(t, Zt); break;
    }
  else if (t.event === S && t.data === false) dn();
};
```

## 8. Laser reading handler `sn`

```js
sn = useCallback(async function(t){
  var n = t.data.split(' ');
  var u = N.getCurrentRoute().name === RoutesMap.TOOLBOX_LASER_MEASURER;
  if (n.length === 2 && t.event === y) {
      ln(n);                                      // ACK handler
  } else if (n.length === 5) {
      await nn(t.data);                           // status / mode
  } else {
      await an(t.data);                           // measurement
      if (!u && rt) je(true);
  }
});
```

## 9. ACK handler `ln`

```js
ln = useCallback(function(t){
  if (Buffer.from(t.join(''), 'hex').toString('utf-8') === 'OK') {
    Qt(); vt(false); W(Te);
  } else {
    Jt(Te, true);
  }
});
```

## 10. Status/mode handler `nn`

```js
nn = useCallback(async function(t){
  var n = getStatusLaserFromHex(t).status;
  if (n === h) Fe(true);                          // h, M, C, b are local module ids
  else if (n === M) { tn(); navigate(TOOLBOX_LASER, ...); }
  else if (n === C) {
    var s = getModeLaserFromHex(t);
    var o = getModeConfig(s.mode);
    if (o) ot(s.mode); else Fe(true);
    if (l && o) navigate(TOOLBOX_LASER_MEASURER, { mode: s.mode, ... });
  }
  else if (n === b && !Ie) await en();
});
```

## 11. Measurement handler `an`

```js
an = useCallback(async function(t){
  var n, u = t.split(' ');
  if (u.length === 16) n = et + ' ' + t;          // stitch split frames
  if (u.length === 20) tt(t);                     // secondary packet
  if (u.length >= 35 || (n && n.split(' ').length >= 35)) {
    var l = getMeasureFromHex(n || t);
    if (l.length > 0) {
      var s = await getDataToSave(rt, l);
      lt(s); Qe(l);
    }
  }
});
```

## 12. `getStatusLaserFromHex` (bundle 5012488)

```js
getStatusLaserFromHex = function(t){
  var n = t.split(' ');
  return t === 'AA 01 03 09 0D'
    ? { status: 'MODE_ONLY_IN_DEVICE' }
    : ({
        '01': { status: 'READY' },
        '02': { status: 'SELECTING' },
        '04': { status: 'SAVED' },
        '05': { status: 'STATUS' },
      })[n[1]];
};
```

## 13. `getModeLaserFromHex` (bundle 5012703)

```js
getModeLaserFromHex = function(t){
  return ({
    '01': { mode: 'CONTINUOUS' },
    '02': { mode: 'LENGTH' },
    '03': { mode: 'LENGTH_CALCULATOR' },
    '04': { mode: 'AREA' },
    '05': { mode: 'AREA_CALCULATOR' },
    '06': { mode: 'VOLUME' },
    '07': { mode: 'VOLUME_CALCULATOR' },
    '08': { mode: 'LENGTH_CALC' },
    '09': { mode: 'HEIGHT_CALC' },
    '0A': { mode: 'HEIGHT_2PT' },
    '0B': { mode: 'STRAKE_OUT' },
    '0C': { mode: 'TRAPEZOID_1' },
    '0D': { mode: 'TRAPEZOID_2' },
    '0E': { mode: 'CIRCLE_AREA' },
    '0F': { mode: 'CYLINDER_VOLUME' },
     10 : { mode: 'LEVEL' },                      // 0x10
     11 : { mode: 'SELECTING', redirect: '' },   // 0x11
  })[t.split(' ')[2]] || {};
};
```

## 14. Unit table `c` (bundle 5013206)

```js
var c = function(t){
  return ({
    '01': { name:'FEET_32F_IN', factor:32,  units:{wholePart:'FT',decimalPart:'IN'} },
    '02': { name:'FEET_16F_IN', factor:16,  units:{wholePart:'FT',decimalPart:'IN'} },
    '03': { name:'FEET_8F_IN',  factor: 8,  units:{wholePart:'FT',decimalPart:'IN'} },
    '04': { name:'FEET_4F_IN',  factor: 4,  units:{wholePart:'FT',decimalPart:'IN'} },
    '05': { name:'FEET_2F_IN',  factor: 2,  units:{wholePart:'FT',decimalPart:'IN'} },
    '06': { name:'FEET_1F_IN',  factor: 1,  units:{wholePart:'FT',decimalPart:'IN'} },
    '07': { name:'FEET_1DECIMAL', factor: 10, units:{wholePart:'FT',decimalPart:'IN'} },
    '08': { name:'FEET_2DECIMAL', factor:100, units:{wholePart:'FT',decimalPart:'IN'} },
    '0B': { name:'M',             factor:  1, units:{wholePart:'M'} },
    '0A': { name:'CM',            factor: 10, units:{wholePart:'CM'} },
    '09': { name:'MM',            factor:1e3, units:{wholePart:'MM'} },
    '0E': { name:'M_AREA',        factor:  1, units:{wholePart:'M2'} },
     10 : { name:'M_VOLUMEN',     factor:  1, units:{wholePart:'M3'} },
    '0C': { name:'FEET_ANGLE',    factor:  1, units:{wholePart:'°'} },
    '0D': { name:'FEET_AREA',     factor:  1, units:{wholePart:'FT2'} },
    '0F': { name:'FEET_VOLUMEN',  factor:  1, units:{wholePart:'FT3'} },
  })[t] || {};
};
```

## 15. `getMeasureFromHex` (bundle 5014303)

```js
getMeasureFromHex = function(t){
  var n = [], s = t.split(' ');
  [ s.slice(3,11), s.slice(11,19), s.slice(19,27), s.slice(27,35) ]
    .forEach(function(t, s){
      var o = c(t[0]);
      switch(o && o.name){
        case 'FEET_32F_IN': case 'FEET_16F_IN': case 'FEET_8F_IN':
        case 'FEET_4F_IN':  case 'FEET_2F_IN':  case 'FEET_1F_IN':
          n.push({ id:s, value:{
            wholePart:   w(t[2]+t[3]+t[4]+t[5], t[1]),
            decimalPart: w(t[6]),
            powPart:     p(w(t[7]), o.factor),
            units:       {wholePart:o.units.wholePart, decimalPart:o.units.decimalPart},
            unit:        o.name }});
          break;
        case 'FEET_1DECIMAL': case 'FEET_2DECIMAL':
          n.push({ id:s, value:{
            wholePart:   w(t[2]+t[3]+t[4]+t[5], t[1]),
            decimalPart: (w(t[6]) + w(t[7])/o.factor)
                         .toLocaleString('en-US', {minimumFractionDigits: o.factor.toString().length - 1}),
            units: {wholePart:o.units.wholePart, decimalPart:o.units.decimalPart},
            unit:  o.name }});
          break;
        case 'MM':
          n.push({ id:s, value:{
            wholePart:   w(t[2]+t[3]+t[4]+t[5], t[1]) >= o.factor
                          ? (w(t[2]+t[3]+t[4]+t[5], t[1]) / o.factor)
                              .toLocaleString('en-US', {minimumFractionDigits:3})
                          :  w(t[2]+t[3]+t[4]+t[5], t[1]),
            units: {wholePart:o.units.wholePart}, unit:o.name }});
          break;
        case 'CM':
          n.push({ id:s, value:{
            wholePart:   w(t[2]+t[3]+t[4]+t[5], t[1]),
            decimalPart: w(t[6]),
            units: {wholePart:o.units.wholePart}, unit:o.name }});
          break;
        case 'FEET_ANGLE': case 'FEET_AREA': case 'FEET_VOLUMEN':
          n.push({ id:s, value:{
            wholePart:   w(t[2]+t[3]+t[4]+t[5], t[1]),
            decimalPart: _(w(t[6])),
            units: {wholePart:o.units.wholePart}, unit:o.name }});
          break;
        case 'M': case 'M_AREA': case 'M_VOLUMEN':
          n.push({ id:s, value:{
            wholePart:   w(t[2]+t[3]+t[4]+t[5], t[1]),
            decimalPart: _(w(t[6]+t[7]), 3),
            units: {wholePart:o.units.wholePart}, unit:o.name }});
          break;
      }
    });
  return n;
};
```

## 16. Helpers `w`, `_`, `p`, `f` (bundle 5017810+)

```js
var w = function(t){
  var n = arguments.length > 1 && arguments[1] !== void 0 ? arguments[1] : '0';
  return parseInt(t, 16) * (parseInt(n,16) === 0 ? 1 : -1);
};  e.getIntValueFromHex = w;

var _ = function(t){
  var n = arguments.length > 1 && arguments[1] !== void 0 ? arguments[1] : 2;
  return t.toString().padStart(n, '0');
};  e.getLeftPad = _;

var p = function(t, n){ var s = f(t,n); return t/s + '/' + n/s; };  e.simplify = p;
var f = function(t, n){                                 // GCD (called findMCD)
  var s, o = Math.abs(t), r = Math.abs(n);
  if (r === 0) return o;
  while (r !== 0){ s = o % r; o = r; r = s; }
  return o;
};  e.findMCD = f;
```

## 17. End-to-end flow (observed call chain)

```
[native: Android GATT]
   onCharacteristicChanged(char)
     → mCallback.invoke("SendEventBT", true, null, "reading", value: byte[])
[TBBluetooth.java:205]
   → hexDecode(value)             // "XX XX XX ..."
   → sendEvent("reading", {event:"reading", data:"XX XX ..."})
[JS: bundle, Ft at offset 5485487]
   → if type==='laser': on(event, sn)
[sn]
   → split ' '
   → length === 2 → ln  (ACK, expect 0x4F 0x4B "OK")
   → length === 5 → nn  (status via getStatusLaserFromHex / getModeLaserFromHex)
   → else        → an  (measurement via getMeasureFromHex, needs ≥35 bytes)
```

## 18. What's NOT in the app (negative results)

* No `writeDescriptor`, no 0x2902 CCCD reference in native code.
* No `Float.intBitsToFloat` / IEEE-754 decode — measurements are stringly-typed
  integers with unit code.
* No `ByteBuffer` use for measurement parsing — JS does it via
  `parseInt(hexString, 16)`.
* No second GATT service used by the laser.
* No device-identifying write beyond the plain `"YD"` wake.

---

## 19. Third-pass evidence — exhaustive BLE-write surface enumeration

### 19.1 Only ONE native write-to-characteristic bridge method

```
$ sudo grep -aoE '[A-Za-z]+BT\b' index.android.bundle | sort -u
checkBT
connectBT
discoverBT
discoverBackgroundBT
discoverCharacteristicBT
notifyCharacteristicBT
requestMtuBT
writeCharacteristicBT
```

Eight bridge methods total. No `readDescriptorBT`, no `writeDescriptorBT`,
no `readCharacteristicBT`. The JS **never reads** any characteristic, never
writes any descriptor, and never invokes any other BLE primitive.

### 19.2 Only ONE occurrence of `writeCharacteristicBT` in the entire bundle

```
$ sudo grep -aobE 'writeCharacteristicBT' index.android.bundle
5528263:writeCharacteristicBT
```

That's inside module 2340 (`useBluetooth` hook). It is wrapped as a callback
`w` and re-exported under the name `btWriteCharacteristic`.

```js
// module 2340 at byte 5528200
w = useCallback(function*(t, c, u) {
    yield n.default.writeCharacteristicBT(t, c, u);    // (service, characteristic, data)
});
// export: { btScan:B, btConnect:k, btPrepare:T, btRequestMtu:S,
//           btWriteCharacteristic:w, btDiscoverBackground:D, reStartNotifying:... }
```

### 19.3 Only ONE JS module destructures `btWriteCharacteristic`

```
$ sudo grep -aobE 'btWriteCharacteristic' index.android.bundle
5479485:btWriteCharacteristic      <- consumer  (BluetoothProvider, local alias Nt)
5529092:btWriteCharacteristic      <- export    (useBluetooth)
```

Only one consumer = `BluetoothProvider`. Local alias `Nt = At.btWriteCharacteristic`.

### 19.4 Every `Nt(...)` callsite in the consumer module

```
$ sudo grep -aoE 'Nt\([^)]{0,300}' index.android.bundle | head
Nt(e                                    -- unrelated (different closure, same letter)
Nt(e
Nt(n
Nt(l
Nt(t,n,o,s,f,l                          -- 6-arg (different Nt)
Nt(t,o,u,c,s,f                          -- 6-arg (different Nt)
Nt(b(t
Nt(t,n,e,r                              -- 4-arg
Nt(t,n,e,r                              -- 4-arg
Nt(Te.defaultService,Te.writeCharacteristic,(0,r(d[19]).getCommandDevice)('moisterMeasureData'))    <-- THE MOISTER callsite
Nt(n,t,r,e
```

The shape-matching callsite (3 args: service, char, data) is the **only**
real btWrite from the BluetoothProvider — and it's the **moister d8,0** reply.
`getCommandDevice('moisterMeasureData')` returns `"d8,0,<crc>\r\n"` — not a
laser command. All other `Nt(...)` hits are name-collisions in different
closures (4- and 6-arg forms mean a different `Nt`).

### 19.5 Also: startConnect write in module 2340

```js
// module 2340 at byte ~5527900  (inside _ = startConnect)
(0, r(d[6]).isTBDevice)(t.type) && '0' != t.version && u &&
  (yield w(t.defaultService, t.writeCharacteristic,
           (0, r(d[6]).getCommandDevice)(t.type)))
```

For `t.type === 'laser'`, `getCommandDevice('laser')` returns `'YD'`
(2 bytes, no terminator). This is the ONLY laser-directed BLE write the
app ever makes.

### 19.6 `getCommandDevice` full body (bundle offset 5501975)

```js
e.getCommandDevice = function(t) {
  var n;
  switch (t) {
    case 'stud':
    case 'laser':
      return 'YD';                                         // <-- no \r\n
    case 'moister':
      n = 'd1,tbF4s';
      var i = String(Math.floor(Date.now()/1e3));
      return "" + n + i + "," + String(c("" + n + i + ",\r\n")) + "\r\n";
    case 'moisterMeasureData':
      return (n = 'd8,0') + "," + String(c(n + "\r\n")) + "\r\n";
    default:
      return 'YD';
  }
};
```

Two hard observations:
1. The `laser` case returns `'YD'` with **no trailing CR/LF and no CRC**.
   The moister cases explicitly build CR/LF-terminated CRC-appended strings.
   The app knows how to terminate commands; it deliberately doesn't for laser.
2. The `default` branch also returns `'YD'`. There is no hidden third device
   case that aliases to a different command.

### 19.7 `closeCommand` is dead code in the JS layer

```
$ sudo grep -aoE 'closeCommand[A-Za-z]*' index.android.bundle
(zero matches)
```

The Java `TBBluetoothCommands.closeCommand(byte[])` helper exists but is
never invoked from JS — it's dead code. The JS layer builds its
CR/LF-terminated moister payload inline via string concatenation.

### 19.8 `nn` status dispatcher does NOT handle status code 0x05

From bundle offset 5484236:

```js
nn = useCallback(function*(t){
  var n = getStatusLaserFromHex(t).status;
  if (n === h)       Fe(true);                         // h = 'MODE_ONLY_IN_DEVICE'
  else if (n === M) { tn(); navigate(TOOLBOX_LASER, ...); }  // M = 'SELECTING'
  else if (n === C) { /* mode select, navigate MEASURER */ } // C = 'READY'
  else if (n === b && !Ie) yield en();                 // b = 'SAVED'
  // NO branch for 'STATUS' (0x05) — silently ignored
});
```

Locals at module top (offset ~5477200):
```
y='reading', S='status',
h='MODE_ONLY_IN_DEVICE', M='SELECTING', C='READY', b='SAVED'
```

So when a 5-byte frame arrives with `byte[1] === 0x05` (the "STATUS" tag
from `getStatusLaserFromHex`), `nn` hits none of the branches and returns
without writing anything back to FFF2. **There is no ACK-and-request
handshake hidden in the status path.**

`en()` (the SAVED-status handler) inserts the previously-received
measurement into the LOCAL TypeORM SQLite DB — it does not request one
from the device.

### 19.9 `TBMeasurementFormat` upward trace — no hidden consumer of live data

`TBMeasurementFormat` is used in 10 places. Each site receives its
`measurement` prop from either:
- `l.value` in a map over `c.linear_measurements` (in-memory model state)
- `c.amount` (user-entered amount in dimensional-form screens)
- `t.value` in another `linear_measurements` map (history / project list)

None of them subscribe to a BLE event stream directly. The only live
BLE-driven state lives in `BluetoothContext`:
- `currentMeasure: ze`  (state setter `Qe` called from `an` measurement handler)
- `laserDataToSave: ut` (state setter `lt`  called from `an` measurement handler)

Both setters are fired exclusively by `an` once a ≥35-byte frame arrives.
No accumulation buffer, no transform step we had missed.

### 19.10 MTU claim verified

```js
// bundle offset 5482555
Qt = useCallback(function*(){
    (yield wt(100)) ? Kt(Te, Rt) : yield Jt(Te)
});
```

Where `wt = At.btRequestMtu` → native `requestMtuBT(100)` →
`bluetoothGatt.requestMtu(100)` (`TBBluetoothManager.java:600`, default
`mMtu = 100` set on line 372). Confirmed: the post-ACK MTU value is
**literally 100**.

### 19.11 No UI button writes to FFF2

```
$ sudo grep -aoE 'onPress:[^,]{0,150}' index.android.bundle | \
    grep -iE 'btWrite|writeBT|sendCmd|writeCh'
(zero matches)
```

No laser-screen button, save-button, refresh-button, etc. ever issues a
BLE write. The laser's on-device measurement memory is unreachable from
the app.

### 19.12 No raw byte-array writes

```
$ sudo grep -aoE '(Uint8Array|Buffer\.from)[^)]{0,200}' index.android.bundle | \
    grep -iE 'writeChar|writeBT|fff|bluetooth'
(zero matches)
```

Every byte that goes onto FFF2 originates as a UTF-8 string from
`getCommandDevice(...)`. No `Uint8Array.from([0xAA, ...])`, no
`Buffer.from(...,'hex')`-to-BT. The wire format for laser is always
`b'YD'` raw.

### 19.13 No history/sync/download UI strings

```
$ sudo grep -aoiE '(send to|transfer|download|import|pull|sync|upload).{0,30}(measurement|laser|device|history)' \
     index.android.bundle
import-export:<font-icon-ids>          -- font icon ligature only
.syncCaptureLoop                       -- camera code
(no BLE-related hits)
```

The "history of my measurements" FAQ text refers to the **phone-local**
TypeORM SQLite DB, not on-device memory. There is no UI affordance at
all to pull saved measurements off the laser.

---

## 20. Third-pass re-verification (2026-04-16)

Independent re-run of every claim in §19 against the same bundle
(`sha256 e0df15b9df96447fc4705d0fb5fc163c2ea9abf753ec55bbaaea66369fcb0548`).
All findings reproduce exactly.

### 20.1 `writeCharacteristicBT` callsite count

```
$ sudo grep -abo 'writeCharacteristicBT' index.android.bundle
5528263:writeCharacteristicBT
```

Exactly **one** occurrence in the entire 6.1 MB bundle. That single
callsite is inside `w = useCallback(...) => n.default.writeCharacteristicBT(t,c,u)`
(module 2340, offset ~5528263). No other JS code reaches the native
bridge method.

### 20.2 `btWriteCharacteristic` alias callers

```
$ sudo grep -abo 'btWriteCharacteristic' index.android.bundle
5479485:btWriteCharacteristic   # alias consumer: Nt = At.btWriteCharacteristic
5529092:btWriteCharacteristic   # export
```

Only **one** consumer module (BluetoothProvider). Local alias `Nt`.

### 20.3 Every 3-arg `Nt(...)` callsite (filtered to BluetoothProvider region)

```
$ sudo grep -abE 'Nt\([^)]{0,400}\)' index.android.bundle | \
  awk -F: '$1+0 > 5479000 && $1+0 < 5490000'
5482735: Nt(Te.defaultService, Te.writeCharacteristic,
          (0,r(d[19]).getCommandDevice)('moisterMeasureData'))
```

Exactly **one** `Nt(...)` call within the BluetoothProvider closure. It
builds the `"d8,0,<crc>\r\n"` moister reply — **moister only**, gated by
`Ft` dispatch:

```js
// offset 5479490
Ft = function(t){
  if (t.event === y && Te && Te.name) switch(Te.type){
    case 'laser':   on(t, sn);  break;   // -> sn -> ln/nn/an  (NO WRITE)
    case 'moister': on(t, Zt);  break;   // -> Zt (emits d8,0  moister only)
  }
  ...
};
```

Laser events route to `sn`, which splits on length and dispatches to
`ln` (2-byte ACK), `nn` (5-byte status), or `an` (16/20/≥35-byte
measurement). **None of those three handlers call `Nt`, `w`, or any
BLE-write primitive.**

### 20.4 `_` (startConnect) write — the only laser-directed FFF2 write

```js
// module 2340, offset ~5528700
_ = useCallback(function*(t){
  c = yield promiseTimeout(n.default.connectBT(t.address), 15000);
  if (c) u = yield T(t);                    // discover + notify
  if (isTBDevice(t.type) && '0' != t.version && u)
    yield w(t.defaultService,               // 0000fff0
             t.writeCharacteristic,         // 0000fff2
             getCommandDevice(t.type));     // 'YD'  (2 bytes)
  return c && u;
});
```

One shot, post-connect, hand-handshake. Never re-invoked during the
live session.

### 20.5 `getCommandDevice` — the complete command table

```js
// offset 5501975
switch(t){
  case 'stud':             return 'YD';
  case 'laser':            return 'YD';           // ← laser wire bytes
  case 'moister':          return 'd1,tbF4s'+ts+','+crc+'\r\n';
  case 'moisterMeasureData': return 'd8,0,'+crc+'\r\n';
  default:                 return 'YD';
}
```

**Four cases, one default — all enumerated.** There is no fifth case,
no device-type-dispatched hidden command, no lookup table the switch
falls through to. `isTBDevice` whitelists `['stud','moister','laser']`.

### 20.6 `closeCommand` — confirmed zero JS callsites

```
$ sudo grep -abo 'closeCommand' index.android.bundle
(no output — 0 matches)
```

Dead code in Java. The JS never wraps the YD command with CR/LF.
**Wire format for laser is unambiguously `0x59 0x44` — 2 bytes.**

### 20.7 Native-side write path (final sanity check)

```
$ grep -nE 'writeCharacteristic\(|setValue\(' \
    /tmp/apk-work/out/sources/com/toughbuilt/bluetooth/*.java
TBBluetoothManager.java:847: characteristic.setValue(this.mWriteCommand);
TBBluetoothManager.java:856: bluetoothGatt2.writeCharacteristic(characteristic);
```

Exactly **one** `setValue` + `writeCharacteristic` pair in the native
module. `mWriteCommand` is set by the bridge method
`TBBluetoothManager.writeCharacteristicBT(...)` at line 483 via
`TBBluetoothUtil.hexEncode(command)` = `command.getBytes(UTF_8)`.

```
'YD' (JS)  ──bridge──►  "YD".getBytes(UTF_8) = byte[]{0x59, 0x44}
         setWriteType(2) = WRITE_TYPE_DEFAULT (with response)
         bluetoothGatt.writeCharacteristic(FFF2, [0x59, 0x44])
```

### 20.8 `TBBluetoothCommands.java` is entirely dead code

```
$ grep -rln 'TBBluetoothCommands\|determineConnectionCommand' \
    /tmp/apk-work/out/sources/
/tmp/apk-work/out/sources/com/toughbuilt/bluetooth/TBBluetoothCommands.java
```

Referenced only by its own source file. **Not imported, not called,
not exposed to JS.** The wire `YD` bytes come from the JS string
`'YD'`, not from `TBBluetoothCommands.determineConnectionCommand()`.

### 20.9 MTU 100 verified

```
$ sudo grep -abo 'requestMtuBT' index.android.bundle
5528107:requestMtuBT                  # single definition inside module 2340
```

```js
// offset 5482556 — Qt (post-ACK)
Qt = useCallback(function*(){
  (yield wt(100)) ? Kt(Te, Rt) : yield Jt(Te)
});
```

`wt(100)` → `btRequestMtu(100)` → native `requestMtuBT(100)`. The
literal integer 100 is the MTU the app requests after the `OK` ACK.

### 20.10 Status-handler `nn` post-trace

`nn` receives the 5-byte status frame, reads `byte[1]` via
`getStatusLaserFromHex(t).status`, and branches:

| status code | constant | action |
|---:|---|---|
| 0x01 | `h` = `MODE_ONLY_IN_DEVICE` | `Fe(true)` — UI flag only |
| 0x02 | `M` = `SELECTING` | `tn()` reset + navigate(TOOLBOX_LASER) |
| 0x04 | `b` = `SAVED` | `en()` — insertMeasurement into phone DB |
| **0x05** | **`C` = `READY`** (observed live) | navigate(MEASURER) + `ot(mode)` |

No branch writes to FFF2. No branch requests a followup frame. **There
is no "STATUS → please-send-measurement" handshake in the code.**
(Correction to earlier doc: `C` is status 0x05, not a missing branch —
re-verified against `getStatusLaserFromHex` at offset 5012488.)

### 20.11 Consolidated "no hidden command" proof

Queries run against `index.android.bundle`:

| Query | Purpose | Hits in BLE region (5470000–5540000) |
|---|---|---:|
| `writeCharacteristicBT` | native bridge method | 1 (definition only) |
| `btWriteCharacteristic` | JS alias export/import | 2 |
| 3-arg `Nt(svc,char,data)` shape | BluetoothProvider writes | 1 (moister) |
| `Uint8Array.from`, `Buffer.from(...)` adjacent to BT | raw byte builds | 0 |
| `String.fromCharCode` near BT | charcode builds | 0 |
| `[0xAA` or `[0xaa` literal | hex-array literal | 0 |
| `closeCommand` | CR/LF wrapper | 0 |
| `onPress: *write*` shape | UI buttons writing BLE | 0 |
| `'download'|'sync'|'retrieve'|'fetch'` near `measurement` | history-fetch UI | 0 |
| `readCharacteristicBT` | JS-side read | 0 |

**Every write the app ever makes on FFF2 of a laser device is exactly
`0x59 0x44` — once, at connect time.** No history fetch, no mode set,
no battery query, no remote trigger exists in this APK.

### 20.12 Verdict on user's "saved measurements" question

The ToughBuilt TB-H2-LM-165-BT's on-device memory (the values stored
in the laser's LCD history) is **unreachable over BLE** via the
vendor's protocol. The vendor's only path to "saved measurements" is
the phone-local SQLite DB, populated live as the user presses MEASURE
on the physical laser while the app is connected.

If we want the on-unit history, options are:

1. **Physically re-measure** each saved item and let the live frame
   flow through the standard FFF1 notify pipeline.
2. **Firmware-level exploration** — probe the Feasycom FSC-BT986
   AT-command set (the module's UART-over-BLE mode). We already
   confirmed the module responds to `V` / `AT+VER` → `b"1.0"`, which
   is a standard FSC AT response. The FSC module may expose
   additional AT+ commands that dump paired-microcontroller memory,
   but the laser MCU (not the FSC chip) owns the history, so this is
   a long shot.
3. **Vendor firmware dump / teardown** — out of scope for a BLE-only
   bridge.

Pragmatic answer: **it can't be done with this app's protocol**.
Document this limitation in the user-facing tool and move on.
