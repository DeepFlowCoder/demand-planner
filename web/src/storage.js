// Where the manager's orders live: this browser (no account) or Firestore under an anonymous session.
const LOCAL_KEY = "demand-planner:orders:v1";

export const orderKey = (store, date) => `${store}_${date || "apertura"}`;

class LocalStorageBackend {
  label = "Guardado en este navegador";
  note = "En modo navegador nada sale de tu equipo: tus pedidos viven solo en este navegador y se borran con el botón de abajo.";

  read() {
    try {
      return JSON.parse(localStorage.getItem(LOCAL_KEY) || "{}");
    } catch {
      return {};
    }
  }

  async get(key) {
    return this.read()[key] || null;
  }

  async put(key, doc) {
    const all = this.read();
    all[key] = doc;
    localStorage.setItem(LOCAL_KEY, JSON.stringify(all));
  }

  async all() {
    return Object.values(this.read());
  }

  async clear() {
    localStorage.removeItem(LOCAL_KEY);
  }
}

class FirebaseBackend {
  constructor(config) {
    this.config = config;
    this.label = "Guardado en tu sesión anónima";
    this.note = "Tus pedidos se guardan en Firestore (Google), ligados a una sesión anónima sin nombre ni correo; el botón de abajo los borra.";
    this.ready = this.start();
  }

  async start() {
    const [{ initializeApp }, auth, store] = await Promise.all([
      import("firebase/app"),
      import("firebase/auth"),
      import("firebase/firestore"),
    ]);
    const app = initializeApp(this.config.firebase);
    this.auth = auth.getAuth(app);
    this.db = store.getFirestore(app);
    if (this.config.emulator) {
      auth.connectAuthEmulator(this.auth, this.config.emulator.auth, { disableWarnings: true });
      store.connectFirestoreEmulator(this.db, this.config.emulator.firestoreHost, this.config.emulator.firestorePort);
    }
    this.fs = store;
    const user = this.auth.currentUser || (await auth.signInAnonymously(this.auth)).user;
    this.uid = user.uid;
  }

  async collection() {
    await this.ready;
    return this.fs.collection(this.db, "users", this.uid, "orders");
  }

  async get(key) {
    const collection = await this.collection(); // awaited first: `this.fs` is set while it resolves
    const ref = this.fs.doc(collection, key);
    const snapshot = await this.fs.getDoc(ref);
    return snapshot.exists() ? snapshot.data() : null;
  }

  async put(key, doc) {
    const collection = await this.collection();
    await this.fs.setDoc(this.fs.doc(collection, key), doc);
  }

  async all() {
    const collection = await this.collection();
    const snapshot = await this.fs.getDocs(collection);
    return snapshot.docs.map((d) => d.data());
  }

  async clear() {
    const collection = await this.collection();
    const snapshot = await this.fs.getDocs(collection);
    await Promise.all(snapshot.docs.map((d) => this.fs.deleteDoc(d.ref)));
  }
}

export function openBackend(config) {
  return config.mode === "firebase" ? new FirebaseBackend(config) : new LocalStorageBackend();
}
