# ToughBuilt Connect — Local Auth Bypass Plan

Research-only audit of `com.tbconnectv2` (APK sha256 `e0df15b9df96447fc4705d0fb5fc163c2ea9abf753ec55bbaaea66369fcb0548`) to make the app usable against a local stub when the real backend (`app.tbconnect.toughbuilt.com`) is dead.

All offsets refer to `/tmp/apk-work/out/resources/assets/index.android.bundle` (single-line minified RN bundle, 6.4 MB).

---

## Executive Summary

The auth gate is a single React context (`AuthContext`) driven by one boolean: `isLogged = !!w.token`, where `w` is an in-memory copy of a SQLite row from an `auth(uuid, token, email)` table. The app does **not** use AsyncStorage for auth, does **not** pin TLS certs (default OkHttp, no `CertificatePinner.Builder` calls, no `network_security_config.xml`), and sends `Authorization: Bearer <token>` to `https://app.tbconnect.toughbuilt.com/api`. The home screen (`MENU`) makes **zero** network calls on load — only `/me`, `/user/profile`, and `/user/email` are triggered from the Account screen. **Recommended path: seed the SQLite `auth` table via `adb` (Path C). Zero code changes, zero stub server, zero cert trust gymnastics.** If the user later navigates into Account, spin up a minimal HTTPS stub with DNS override (Path A) serving just `GET /me`, `PATCH /user/profile`, and `POST /logout`.

---

## 1. Auth Gate Trace

### 1.1 Root navigator (module 400)

Bundle offset ≈ position of literal `initialRouteName:ae.MENU`:

```js
// AuthContext consumer, inside the root Navigator component
var Ee = t.default.useContext(r(d[52]).AuthContext),
    le = Ee.isLogged,   // bound to !!w.token
    ce = Ee.isLoading,  // splash flag
    re = Ee.isNew;      // post-register onboarding flag

// ... Screen list 'me' holds both MENU stack + LogIn stack screens ...

return React.createElement(NavigationContainer, null,
  ce && <Navigator>…SPLASH…</Navigator>,                              // loading
  !ce && le && re && <te.default />,                                  // logged-in + fresh register → onboarding
  !ce && le && !re && <BluetoothProvider>                             // logged-in, normal → MAIN APP
      <Navigator initialRouteName={ae.MENU}>{oe}</Navigator>
    </BluetoothProvider>,
  !ce && !le && <Navigator>…LogIn / Register / ResetPassword…</Navigator>  // not logged in
);
```

The **only** variable that unlocks `MENU` is `le` (`isLogged`). `isLogged` is defined exactly once:

### 1.2 AuthProvider (module 943, bundle offset 2 379 628)

```js
var f = createContext({});
e.AuthContext = f;
e.AuthProvider = function(c) {
  var [O, P] = useState(true);      // isLoading
  var [w, A] = useState({});        // auth state (token, email, uuid, isNew)
  var [_, x] = useState({});        // user profile cache

  // Hydrate from SQLite on mount
  var N = async function () {
    try {
      var t = await selectAll();                         // module 958 → SELECT * FROM auth
      if (t.success && t.data.auth[0]) {
        var n = t.data.auth[0];
        var u = { uuid: uuidv4(), token: n.token, email: n.email };
        configureAxiosHeaders(n.token);                  // sets "Authorization: Bearer <token>"
        A(u);                                            // state.w = {uuid,token,email}
      }
    } catch (e) {}
  };
  var S = async function (t) {                           // setAuth
    var n = Object.assign({}, t, { uuid: null });
    await insertOrUpdate(n);                             // module 1702
    configureAxiosHeaders(t.token);
    A(t);
  };
  var C = async function (t) {                           // clearAuth(email)
    await removeByEmail(t);
    A({});
  };
  var D = function (t) { A(n => Object.assign({}, n, { isNew: t })); };

  useEffect(() => { (async () => {
    await DBProvider.init();    // runs TypeORM migrations incl. CREATE TABLE auth
    await N();
  })(); }, []);

  var E = useMemo(() => ({
    auth: w, setAuth: S, user: _, setUser: x,
    isLoading: O, setIsLoading: P,
    isLogged: !!w.token,        // ← THE GATE
    clearAuth: C, isNew: w.isNew, setNew: D
  }), [w,_,O]);

  return <f.Provider value={E}>{c.children}</f.Provider>;
};
```

### 1.3 SQLite schema (migration `1669…`)

```sql
CREATE TABLE IF NOT EXISTS "auth" (
  "uuid"  varchar PRIMARY KEY NOT NULL,
  "token" varchar NOT NULL,
  "email" varchar NOT NULL
);
```

**DB file on device:**
`/data/data/com.tbconnectv2/databases/<name>.db` — name is TypeORM default for `DBProvider.getDatasource()`. Confirm via `adb shell run-as com.tbconnectv2 ls databases/` on a debug build, or pull via root. (The RN app is release-signed so `run-as` is unavailable on stock devices; rooted device or a re-signed debug APK is required to read the path.)

### 1.4 Splash exit (module ≈ 1800, bundle offset 5 885 010)

The splash component fades in/out, then calls `AuthContext.setIsLoading(false)`. This drops `ce` and lets the navigator evaluate `le`.

### 1.5 Login form (bundle offset 5 174 605)

```js
var D = useCallback(() => {
  login(E).then(t => {
    t.success && t.data.token
      ? F({ token: t.data.token, email: E.email })   // setAuth → writes SQLite row
      : (R('credentials', t.message), A(true));
  }).catch(() => R('credentials',
    'The email or password you entered is incorrect. Please try again.'));
}, [R, E, F]);
```

Client-side validation: `validateEmail(E.email)` + `validateRange(E.password, 8, 1e7)` (password must be ≥ 8 chars).

### 1.6 Keys referenced

| Storage | Key / Table | Purpose |
|---|---|---|
| SQLite `auth` table | `(uuid, token, email)` | Auth persistence (the gate) |
| AsyncStorage | `debug` only | RN dev-menu; not auth-related |
| In-memory (`w`) | `{uuid, token, email, isNew}` | Runtime auth state |

No other auth-adjacent persistence exists in the bundle.

---

## 2. API Endpoint Contract

All calls go through a single axios instance (module 1669):

```js
axios.create({
  timeout: 20000,
  baseURL: "https://app.tbconnect.toughbuilt.com/api"
});
// After login:
axios.defaults.headers.Authorization = "Bearer " + token;
```

Every endpoint the bundle can hit:

| Method | Path | Triggered by | Request body | Response body (on success) |
|---|---|---|---|---|
| POST | `/login` | LogIn screen → `login(E)` | `{ email: string, password: string }` | `{ success: true, data: { token: string }, message?: string }` — on failure `success:false` and `message` is shown to user |
| POST | `/register` | Register screen → `createAccount(P)` | `{ email, password, name, phone, specialty, … }` (full profile form; `phone` defaults to `"1234567890"` if blank) | `{ data: { id: <userId>, … } }` — `data.id` is passed to VerifyEmail screen |
| POST | `/email/verify` | VerifyEmail screen → `verifyCode({id, code})` | `{ id: <userId>, code: string }` | `{ data: { token: string } }` — on 401 shows "Invalid verification code" |
| POST | `/password/email` | ResetPassword screen → `resetPassword({email})` | `{ email: string }` | any 2xx JSON (result unused, just navigates to CheckInbox) |
| POST | `/logout` | Account menu → `logout()` | (empty) | any 2xx JSON (result unused, calls `clearAuth(email)`) |
| GET  | `/me` | **AccountScreen mount only** → `getUserInfo()` | — | `{ data: { id, email, name, specialty, image, … } }` |
| PATCH| `/user/profile` | EditProfile save → `setUserInfo(t)` | `{ name, specialty, … }` | `{ data: <updatedUser> }` |
| POST | `/user/email` | AccountEmail screen → `setUserEmail({email})` | `{ email: string }` | `{ success: true }` or `{ success: false }` — controls LOADING/SENT/EDIT UI state |
| POST | `/geolocation/address` | Project map screens | `{ …coords }` | `{ data: {…} }` (unused by auth) |
| POST | `/geolocation/reverse` | Project map screens | `{ lat, lng }` | `{ data: {…} }` (unused by auth) |
| POST | `/share/project` | ShareProject screen | `{ projectId, … }` | (unused by auth) |
| N/A  | `…/api → …/delete-account` | AccountDelete button does `Linking.openURL(...replace('api','delete-account'))` — opens a browser, not an API call | — | — |

**Bundle offsets for verification:**
- `restClient` + `configureAxiosHeaders`: 3 689 121
- Auth endpoints module (login, getUserInfo, setUserInfo, setUserEmail, logout): 3 712 184
- `createAccount` (`/register`): 4 019 256
- `resetPassword` (`/password/email`): 3 724 863
- `verifyCode` (`/email/verify`): 5 892 824

---

## 3. TLS Handling

**No cert pinning is configured.**

Evidence:
1. `grep -n '\.certificatePinner(\|new CertificatePinner(\|CertificatePinner\.Builder' /tmp/apk-work/out/sources/` → zero matches outside the OkHttp library itself. The `okhttp3/CertificatePinner.java` and `okhttp3/OkHttpClient.java` hits are the library classes being instantiated with no pins (`this.pins = new LinkedHashSet()` default).
2. `AndroidManifest.xml` has **no** `android:networkSecurityConfig` attribute.
3. `res/xml/` contains no `network_security_config.xml` — only `imagepicker_provider_paths.xml`, `nfc_tech_filter.xml`, `provider_paths.xml`, `rn_dev_preferences.xml`, `share_download_paths.xml`, `splits0.xml`, and standalone badges.
4. `AndroidManifest.xml` has `android:usesCleartextTraffic="true"` — HTTP would work too.
5. React Native's default axios stack uses the system `HttpURLConnection` / OkHttp trust manager — it honors the user/system CA store.

**Implication:** a DNS override + user-installed CA cert is sufficient to MITM. Since Android 7+ only trusts user CAs if the app opts in via `networkSecurityConfig`, and this app has no such config, **user-CA trust is granted by default for cleartext but NOT for HTTPS to user CAs unless the app targets API 23 or below**. The APK's `targetSdkVersion` needs verification — if ≥ 24, we must either use cleartext (downgrade base URL) or repackage with a `network_security_config.xml` that trusts user CAs. `usesCleartextTraffic="true"` suggests the devs intended to leave cleartext open, so the simplest MITM is: force base URL to HTTP, redirect DNS, done. **But** Path C avoids this entirely.

---

## 4. Recommended Paths

### Path A — HTTPS stub with DNS override and CA trust

**Steps:**
1. On the Android device (rooted or magisk): hosts-override `app.tbconnect.toughbuilt.com` → a LAN IP (e.g., Unraid). On unrooted device: connect through a WireGuard tunnel that uses a custom DNS entry.
2. Run a small Flask/FastAPI server on that IP on port 443 with a self-signed cert.
3. Generate a CA, sign the leaf cert for `app.tbconnect.toughbuilt.com`, install the CA to the Android system store (root required post-API 24, since the app doesn't opt in to user CAs).
4. Implement `/api/login`, `/api/me`, `/api/user/profile`, `/api/user/email`, `/api/logout` with the schemas in §2.

**Pros:** Works for the full Account UI, doesn't require re-signing the APK, preserves update path.
**Cons:** Requires root for system-CA install on modern Android; cert management overhead; DNS override infra; more moving parts than necessary since **MENU doesn't need any of this**.

### Path B — APK patch

Two sub-options:

**B1. Bundle patch — short-circuit `isLogged`.** Replace the literal
```
isLogged:!!w.token
```
with
```
isLogged:!0||!!w.token   // same length, always true
```
at bundle offset ≈ 2 381 637. Requires: unzip APK → edit bundle → repack → zipalign → re-sign with your own keystore. User must uninstall the store version and sideload (signature mismatch).

**B2. Skip the axios calls.** Intercept `restClient()` and return a stub axios — more invasive (multiple call sites to match).

**Pros:** No network infra, works offline.
**Cons:** Loses Google Play updates; re-signing is brittle (bundle offsets shift if RN adds a byte); any screen that does render a real backend call will throw.

### Path C — SQLite seed (RECOMMENDED) ✅

**Steps:**
1. First launch of the app (fresh install): let it run through the LogIn screen and close — this triggers `DBProvider.init()` which executes the migration and creates the `auth` table. The DB file is now at `/data/data/com.tbconnectv2/databases/<name>.db`.
2. Push a seed row via `adb`. On a rooted device or an emulator:
   ```bash
   adb root
   adb shell "sqlite3 /data/data/com.tbconnectv2/databases/<dbname>.db \
     \"INSERT OR REPLACE INTO auth (uuid, token, email) VALUES \
        ('00000000-0000-0000-0000-000000000001', \
         'stub-token-local-only', \
         'local@example.invalid');\""
   adb shell "am force-stop com.tbconnectv2"
   ```
3. Relaunch the app. On mount, `selectAll()` returns the row, `setAuth({token, email})` fires, `isLogged = !!w.token` → `true`, `isNew` is `undefined` → falsy, so the navigator mounts the `MENU` stack with the `BluetoothProvider` wrapper. **Target use case (BLE laser measure) works end-to-end.**
4. If the user later opens the Account screen, `GET /me` will fail (DNS NXDOMAIN). The screen just shows a blank loader (`catch(t){}` swallows it). This is acceptable; if we want a filled profile, stand up the two-endpoint stub from Path A for `/me` and `/user/profile` only.

**Finding the DB filename:** TypeORM in RN with `react-native-sqlite-storage` defaults to the `name` passed to the datasource. Exact name isn't visible in the bundle at the offsets inspected; the quick check is `adb shell ls /data/data/com.tbconnectv2/databases/` after first launch.

**Pros:** Zero APK changes, zero network infra, zero CA gymnastics. Survives app updates. 5-line setup.
**Cons:** Requires root/emulator for `adb shell sqlite3` on a production device. Account/profile screens are non-functional until Path A stub is added.

---

## 5. Minimal Stub Server (only if Path C's Account screen limitation is unacceptable)

Three handlers cover every call path the app takes once seeded:

```python
# Flask pseudocode
@app.get("/api/me")
def me():
    return {"data": {"id": 1, "email": "local@example.invalid",
                     "name": "Local User", "specialty": "",
                     "image": None}}

@app.patch("/api/user/profile")
def patch_profile():
    return {"data": request.json | {"id": 1}}

@app.post("/api/logout")
def logout():
    return {"success": True}
```

Add `/api/login` returning `{"success": True, "data": {"token": "stub-token"}}` if we want to let the user re-login through the UI rather than seeding SQLite.

---

## 6. Decision

**Use Path C.** The deck-tool only needs the BLE path (MENU → device pairing → laser measurements). That path requires zero backend. Seeding the `auth` SQLite row is a 3-line adb shell command and has no maintenance burden. Defer Path A until someone actually needs the Account screen.
