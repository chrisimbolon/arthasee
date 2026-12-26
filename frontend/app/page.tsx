"use client";
// =============================================================================
// === frontend/app/page.tsx ===
// The public marketing landing page — the real root route.
//
// An already-logged-in visitor is sent straight to /dashboard. Everyone else
// sees the page at once: it never waits for the login check.
//
// 26 Dec 2026 — rebuilt phone first (landing.module.css; the old version had
// fixed 120 px side margins and no menu on a phone). Template text is gone:
// everything here is something Arthasee does today. Keep it that way — no
// numbers or guarantees we can't show. Pricing is left out until the real
// packages are decided (Roadmap #77).
// =============================================================================
import { useAuth } from "@/context/AuthContext";
import { Check, Menu, X } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import s from "./landing.module.css";

const MENU = [
  { href: "#fitur",     label: "Fitur" },
  { href: "#keunggulan", label: "Keunggulan" },
  { href: "#tentang",   label: "Tentang" },
  { href: "#testimoni", label: "Testimoni" },
];

const FACTS = [
  { big: "Satu alur",     small: "Estimasi, Work Order, invoice, sampai lunas" },
  { big: "Jurnal otomatis", small: "Setiap transaksi langsung masuk pembukuan" },
  { big: "HP & laptop",   small: "Satu aplikasi untuk semua ukuran layar" },
];

const PHOTO_CARDS = [
  {
    title: "Leads", image: "/services/service-lead-900.webp",
    text: "Catat calon pelanggan yang belum jadi servis: harga kemahalan, pikir-pikir dulu, dan lainnya. Jadi daftar follow-up, bukan hilang begitu saja.",
  },
  {
    title: "Data pelanggan & kendaraan", image: "/services/service-customer.webp",
    text: "Simpan data pelanggan dan semua kendaraan yang pernah mereka bawa, lengkap dengan riwayat servisnya.",
  },
  {
    title: "Estimasi", image: "/services/service-estimasi.webp",
    text: "Buat perkiraan harga sebelum kerja dimulai. Stok baru bergerak setelah pelanggan benar-benar setuju.",
  },
];

const MORE = [
  { title: "Work Order & mekanik", text: "Lihat mobil mana yang antre, sedang dikerjakan, atau menunggu pemeriksaan, dan siapa mekaniknya." },
  { title: "Stok & pembelian", text: "PO, penerimaan barang, retur, dan stock opname. Stok ikut berubah dengan sendirinya." },
  { title: "Invoice & pembayaran", text: "Invoice dibuat dari Work Order. Bisa dibayar bertahap, sisa tagihan selalu terlihat." },
  { title: "Laporan keuangan", text: "Laba rugi, neraca, piutang, utang, dan kas harian, langsung dari transaksi bengkel." },
  { title: "Pengingat servis", text: "Tahu kendaraan mana yang sudah waktunya servis lagi." },
  { title: "Portal pelanggan", text: "Pelanggan bisa memantau pengerjaan mobilnya dan membuat janji servis dari HP." },
];

const WHY = [
  { title: "Pembukuan ikut berjalan", text: "Invoice, pembayaran, dan pembelian otomatis menjadi jurnal. Tidak perlu mencatat dua kali." },
  { title: "Foto di setiap Work Order", text: "Mekanik mengirim foto sebelum, temuan, dan sesudah langsung dari HP-nya." },
  { title: "Stok yang mengingatkan", text: "Arthasee memberi tahu part mana yang perlu diisi lagi sebelum kehabisan." },
];

function Point({ title, text }: { title: string; text: string }) {
  return (
    <li className={s.point}>
      <span className={s.tick}><Check size={15} strokeWidth={3} aria-hidden="true" /></span>
      <div>
        <h3>{title}</h3>
        <p>{text}</p>
      </div>
    </li>
  );
}

export default function RootPage() {
  const { user, loading } = useAuth();
  const router = useRouter();
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    if (!loading && user) router.replace("/dashboard");
  }, [loading, user, router]);

  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setMenuOpen(false); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [menuOpen]);

  const closeMenu = () => setMenuOpen(false);

  return (
    <div className={s.page}>
      <header className={s.nav}>
        <div className={`${s.inner} ${s.navRow}`}>
          <Link href="/" className={s.logo}>
            <Image src="/Logo-teks.png" alt="Arthasee" width={158} height={40} priority />
          </Link>
          <button
            type="button" className={s.menuButton} onClick={() => setMenuOpen(!menuOpen)}
            aria-expanded={menuOpen} aria-controls="menu-utama" aria-label={menuOpen ? "Tutup menu" : "Buka menu"}
          >
            {menuOpen ? <X size={26} aria-hidden="true" /> : <Menu size={26} aria-hidden="true" />}
          </button>
          <nav id="menu-utama" aria-label="Menu utama" className={`${s.menu} ${menuOpen ? s.menuOpen : ""}`}>
            {MENU.map((item) => (
              <a key={item.href} href={item.href} className={s.menuLink} onClick={closeMenu}>{item.label}</a>
            ))}
            <Link href="/login" className={s.menuLink} onClick={closeMenu}>Masuk</Link>
            <Link href="/register" className={`${s.button} ${s.green} ${s.menuCta}`} onClick={closeMenu}>Coba gratis</Link>
          </nav>
        </div>
      </header>

      <main>
        <section className={s.hero}>
          <div className={s.inner}>
            <h1 className={s.heroTitle}>Sistem manajemen bengkel terintegrasi</h1>
            <p className={s.heroText}>
              Arthasee menyimpan data pelanggan, riwayat kendaraan, dan catatan servis bengkel Anda di satu
              tempat, lalu memberi tahu unit mana yang sudah waktunya servis lagi. Sesederhana itu, dan sudah
              bisa dipakai hari ini.
            </p>
            <div className={s.heroButtons}>
              <Link href="/register" className={`${s.button} ${s.orange}`}>Mulai gratis →</Link>
              <a href="#fitur" className={`${s.button} ${s.outline}`}>Lihat yang sudah jalan</a>
            </div>
            <p className={s.trust}>
              <Check size={18} aria-hidden="true" style={{ flexShrink: 0, marginTop: 1 }} />
              <span>Dibangun bareng bengkel sungguhan di Batam, bukan mockup.</span>
            </p>
          </div>
        </section>

        <section id="fitur" className={s.features}>
          <div className={s.inner}>
            <ul className={s.facts}>
              {FACTS.map((f) => (
                <li key={f.big}>
                  <span className={s.factBig}>{f.big}</span>
                  <span className={s.factSmall}>{f.small}</span>
                </li>
              ))}
            </ul>

            <p className={s.kicker}>Fitur</p>
            <h2 className={s.heading}>Solusi lengkap untuk bengkel Anda</h2>

            <div className={s.photoCards}>
              {PHOTO_CARDS.map((c) => (
                <article key={c.title} className={s.photoCard} style={{ backgroundImage: `url('${c.image}')` }}>
                  <div>
                    <h3>{c.title}</h3>
                    <p>{c.text}</p>
                  </div>
                </article>
              ))}
            </div>

            <ul className={s.more}>
              {MORE.map((m) => <Point key={m.title} {...m} />)}
            </ul>
          </div>
        </section>

        <section id="keunggulan" className={`${s.why} ${s.onDark}`}>
          <div className={`${s.inner} ${s.split}`}>
            <div className={s.whyPhoto}>
              <Image src="/features/why-choose-us.webp" alt="Mekanik memakai Arthasee di bengkel" width={1536} height={1024} />
            </div>
            <div>
              <p className={s.kicker}>Keunggulan</p>
              <h2 className={s.heading}>Yang membuat Arthasee berbeda</h2>
              <ul className={s.points}>
                {WHY.map((w) => <Point key={w.title} {...w} />)}
              </ul>
            </div>
          </div>
        </section>

        <section id="tentang" className={s.about}>
          <div className={`${s.inner} ${s.split}`}>
            <div className={s.aboutText}>
              <p className={s.kicker}>Tentang</p>
              <h2 className={s.heading}>Cerita di balik Arthasee</h2>
              <p>
                Arthasee tumbuh dari kebutuhan nyata di bengkel CV. Arya Motor, Batam. Setiap layar dibuat
                bersama orang yang memakainya setiap hari: pemilik, front desk, dan mekanik.
              </p>
            </div>
            <div className={s.aboutPhoto}>
              <Image src="/about/about-workshop.webp" alt="Mekanik mengerjakan mobil di bengkel" width={1536} height={1024} />
            </div>
          </div>
        </section>

        <section id="kontak" className={s.cta}>
          <div className={s.inner}>
            <h2 className={s.heading}>Coba di bengkel Anda</h2>
            <p>Gratis untuk mulai. Tidak perlu kartu kredit.</p>
            <Link href="/register" className={`${s.button} ${s.green}`}>Uji coba gratis</Link>
          </div>
        </section>

        <section id="testimoni" className={`${s.testimonial} ${s.onDark}`}>
          <div className={s.inner}>
            <p className={s.kicker}>Testimoni</p>
            <h2 className={s.heading}>Kata pemakai Arthasee</h2>
            <figure className={s.quote}>
              <blockquote>
                &quot;Pelanggan itu aset kami. Tanpa pelanggan dan sistem yang mengelola mereka, gudang dan
                montir sebanyak apa pun tidak ada gunanya. Arthasee mewujudkan impian saya untuk mengurus
                pelanggan dengan sistem yang handal.&quot;
              </blockquote>
              <figcaption className={s.person}>
                <span className={s.initials} aria-hidden="true">AM</span>
                <span>
                  <span className={s.personName}>I Made Sudarta</span>
                  <span className={s.personShop}>CV. Arya Motor · Batam</span>
                </span>
              </figcaption>
            </figure>
          </div>
        </section>
      </main>

      <footer className={s.footer}>
        <div className={s.inner}>
          <div>© 2026 Arthasee. Kolaborasi Langit Strategi Indonesia dan Kalanara Group.</div>
          <div>ERP bengkel: akuntansi, laporan keuangan, stok, dan pelanggan.</div>
        </div>
      </footer>
    </div>
  );
}
