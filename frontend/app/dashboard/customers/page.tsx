"use client";
// =============================================================================
// === frontend/app/dashboard/customers/page.tsx ===
// =============================================================================
// 12 Dec 2026 — Pelanggan & Kendaraan, one page (Pak Made + a friend from
// another bengkel: two separate pages made one visit two lookups). Design:
// canvas "Pelanggan & Kendaraan", Opsi A — grouped by customer:
//   * each customer is a header row (name, type, phone, number of cars,
//     "+ Kendaraan"), their cars listed under it by plate;
//   * one search box: name, phone, STNK name, email, plate or model;
//   * filter chips from both old pages: Semua · Harus Servis · STNK Segera
//     Habis · Institusi/Tender — in the URL (?filter=due|stnk|institutional),
//     so links and the old /dashboard/vehicles route land on the right view;
//   * a customer with more than 3 cars shows 3, then "Tampilkan N lagi";
//   * Tambah Pelanggan saves the customer and the first car together.
// The data is one request (GET /api/customers/directory/); search and
// filters run in the browser (lib/customerDirectory.ts). Customer and
// vehicle detail pages are unchanged.
import AddCustomerModal from "@/components/customers/AddCustomerModal";
import AddVehicleModal from "@/components/customers/AddVehicleModal";
import { customersApi, DirectoryCustomer, DirectoryVehicle } from "@/lib/api/service";
import {
  DirectoryFilter, DirectoryRow, filterCounts, filterDirectory, FOLD_AFTER, todayISO, vehicleStatuses,
} from "@/lib/customerDirectory";
import { formatDateShortID } from "@/lib/format";
import { AlertTriangle, Briefcase, Calendar, Loader2, Plus, Search, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ReactNode, Suspense, useEffect, useMemo, useState } from "react";

const FILTER_KEYS: DirectoryFilter[] = ["all", "due", "stnk", "institutional"];

function parseFilter(value: string | null): DirectoryFilter {
  return FILTER_KEYS.includes(value as DirectoryFilter) ? (value as DirectoryFilter) : "all";
}

const STATUS_STYLE: Record<string, { background: string; color: string }> = {
  stnk: { background: "var(--danger-light)", color: "var(--danger)" },
  due: { background: "var(--hazard-light)", color: "var(--hazard-ink)" },
  ok: { background: "var(--workshop-lt)", color: "var(--workshop)" },
};

function VehicleRow({ v, today }: { v: DirectoryVehicle; today: string }) {
  return (
    <tr>
      <td style={{ paddingLeft: 30 }}>
        <Link href={`/dashboard/vehicle-detail?id=${v.id}`} className="mono" style={{ fontWeight: 600, color: "var(--rust)", whiteSpace: "nowrap" }}>
          {v.plate_number}
        </Link>
      </td>
      <td>
        {v.brand ? `${v.brand_label} ${v.model_name}` : v.model}{" "}
        <span style={{ color: "var(--steel)" }}>({v.manufacture_year})</span>
        {!v.brand && (
          // An old free-text vehicle: picking Merek/Model on its detail page tidies it.
          <span title="Ditulis bebas sebelum ada daftar merek — pilih Merek & Model di detail kendaraan"
            style={{ marginLeft: 6, fontSize: 11, fontWeight: 600, color: "var(--hazard-ink)", background: "var(--hazard-light)", borderRadius: 4, padding: "1px 6px", whiteSpace: "nowrap" }}>
            rapikan
          </span>
        )}
      </td>
      <td className="mono" style={{ textAlign: "right", whiteSpace: "nowrap" }}>{v.current_odometer_km.toLocaleString("id-ID")} km</td>
      <td className="mono" style={{ whiteSpace: "nowrap" }}>{v.last_service_date ? formatDateShortID(v.last_service_date) : "—"}</td>
      <td>
        <span style={{ display: "inline-flex", gap: 4, flexWrap: "wrap" }}>
          {vehicleStatuses(v, today).map((s) => (
            <span key={s.kind} style={{ ...STATUS_STYLE[s.kind], borderRadius: 99, padding: "3px 10px", fontSize: 11.5, fontWeight: 700, whiteSpace: "nowrap" }}>
              {s.label}
            </span>
          ))}
        </span>
      </td>
      <td />
    </tr>
  );
}

function CustomerGroup({
  row, expanded, onToggle, onAddVehicle, onDelete, confirmingDelete, deleting, today,
}: {
  row: DirectoryRow;
  expanded: boolean;
  onToggle: () => void;
  onAddVehicle: () => void;
  onDelete: (confirmed: boolean) => void;
  confirmingDelete: boolean;
  deleting: boolean;
  today: string;
}) {
  const c = row.customer;
  const total = c.vehicles.length;
  const folded = !row.narrowed && !expanded && row.vehicles.length > FOLD_AFTER;
  const shown = folded ? row.vehicles.slice(0, FOLD_AFTER) : row.vehicles;
  const meta = [
    c.customer_type === "INSTITUTIONAL" ? null : "Perorangan",
    c.phone || "telepon belum diisi",
    total === 0 ? "belum ada kendaraan" : `${total} kendaraan`,
  ].filter(Boolean).join(" · ");

  return (
    <tbody>
      <tr style={{ background: "var(--paper)" }}>
        <th scope="rowgroup" colSpan={5} style={{ textAlign: "left", fontWeight: 400, textTransform: "none", letterSpacing: 0, fontSize: 13, color: "var(--steel)", padding: "11px 14px" }}>
          <span style={{ display: "inline-flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <Link href={`/dashboard/customer-detail?id=${c.id}`} style={{ fontWeight: 700, fontSize: 15, color: "var(--ink)" }}>{c.name}</Link>
            {c.customer_type === "INSTITUTIONAL" && (
              <span style={{ background: "var(--paper-2)", color: "var(--ink-soft)", borderRadius: 4, padding: "2px 7px", fontSize: 11, fontWeight: 700 }}>INSTITUSI/TENDER</span>
            )}
            <span>{meta}</span>
          </span>
        </th>
        <td style={{ textAlign: "right", whiteSpace: "nowrap", padding: "8px 14px" }}>
          <span style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
            {total === 0 && (confirmingDelete ? (
              <>
                <button type="button" className="btn-ghost" onClick={() => onDelete(true)} disabled={deleting}
                  style={{ fontSize: 12.5, padding: "5px 9px", color: "var(--danger)" }}>
                  {deleting ? <Loader2 size={13} style={{ animation: "spin 1s linear infinite" }} /> : "Ya, hapus"}
                </button>
                <button type="button" className="btn-ghost" onClick={() => onDelete(false)} disabled={deleting}
                  style={{ fontSize: 12.5, padding: "5px 9px" }}>Batal</button>
              </>
            ) : (
              <button type="button" className="btn-ghost" onClick={() => onDelete(false)}
                aria-label={`Hapus pelanggan ${c.name}`} title="Hapus pelanggan (belum punya kendaraan)"
                style={{ padding: "5px 8px", display: "inline-flex" }}>
                <Trash2 size={14} />
              </button>
            ))}
            <button type="button" className="btn-ghost" onClick={onAddVehicle} style={{ fontSize: 12.5, padding: "5px 10px", display: "inline-flex", alignItems: "center", gap: 4 }}>
              <Plus size={13} /> Kendaraan
            </button>
          </span>
        </td>
      </tr>
      {shown.map((v) => <VehicleRow key={v.id} v={v} today={today} />)}
      {!row.narrowed && row.vehicles.length > FOLD_AFTER && (
        <tr>
          <td colSpan={6} style={{ paddingLeft: 30, paddingTop: 8, paddingBottom: 8 }}>
            <button type="button" onClick={onToggle} aria-expanded={expanded}
              style={{ background: "none", border: "none", padding: "4px 0", fontWeight: 600, fontSize: 13.5, color: "var(--rust)", cursor: "pointer" }}>
              {expanded ? "Sembunyikan ▴" : `Tampilkan ${row.vehicles.length - FOLD_AFTER} kendaraan lagi ▾`}
            </button>
          </td>
        </tr>
      )}
    </tbody>
  );
}

function CustomersVehiclesContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const filter = parseFilter(searchParams.get("filter"));

  const [customers, setCustomers] = useState<DirectoryCustomer[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [query, setQuery] = useState(searchParams.get("q") ?? "");
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [showAdd, setShowAdd] = useState(false);
  const [addVehicleFor, setAddVehicleFor] = useState<DirectoryCustomer | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const today = useMemo(() => todayISO(), []);

  const load = () => {
    setLoadFailed(false);
    customersApi.directory().then(setCustomers).catch(() => setLoadFailed(true));
  };
  useEffect(() => { load(); }, []);

  const setFilter = (next: DirectoryFilter) => {
    router.replace(next === "all" ? "/dashboard/customers" : `/dashboard/customers?filter=${next}`, { scroll: false });
  };

  const rows = useMemo(() => (customers ? filterDirectory(customers, filter, query) : []), [customers, filter, query]);
  const counts = useMemo(() => (customers ? filterCounts(customers) : { due: 0, stnk: 0, institutional: 0 }), [customers]);
  const vehicleTotal = customers?.reduce((n, c) => n + c.vehicles.length, 0) ?? 0;

  const handleDelete = async (customer: DirectoryCustomer, confirmed: boolean) => {
    if (!confirmed) {
      setConfirmDeleteId(confirmDeleteId === customer.id ? null : customer.id);
      return;
    }
    setDeletingId(customer.id); setActionError(null);
    try {
      await customersApi.remove(customer.id);
      setCustomers((prev) => prev?.filter((c) => c.id !== customer.id) ?? prev);
      setNotice(`${customer.name} dihapus.`);
    } catch (err) {
      const message = (err as { response?: { data?: { message?: string } } })?.response?.data?.message;
      setActionError(message ?? "Gagal menghapus pelanggan.");
    } finally {
      setDeletingId(null); setConfirmDeleteId(null);
    }
  };

  const chips: { key: DirectoryFilter; label: string; icon?: ReactNode }[] = [
    { key: "all", label: "Semua" },
    { key: "due", label: `Harus Servis · ${counts.due}`, icon: <AlertTriangle size={14} /> },
    { key: "stnk", label: `STNK Segera Habis · ${counts.stnk}`, icon: <Calendar size={14} /> },
    { key: "institutional", label: "Institusi/Tender", icon: <Briefcase size={14} /> },
  ];

  const emptyMessage = query.trim()
    ? `Tidak ada pelanggan atau kendaraan yang cocok dengan “${query.trim()}”.`
    : filter === "due" ? "Tidak ada kendaraan yang harus servis."
    : filter === "stnk" ? "Tidak ada STNK yang habis dalam 30 hari."
    : filter === "institutional" ? "Belum ada pelanggan Institusi/Tender."
    : "Belum ada pelanggan — tambahkan yang pertama.";

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, flexWrap: "wrap", marginBottom: 20 }}>
        <div>
          <h1 className="display" style={{ fontSize: 30, marginBottom: 4, textTransform: "none" }}>Pelanggan &amp; Kendaraan</h1>
          <p style={{ color: "var(--steel)", fontSize: 14 }}>
            {customers ? `${customers.length} pelanggan · ${vehicleTotal} kendaraan` : "Memuat…"}
          </p>
        </div>
        <button className="btn-rust" onClick={() => setShowAdd(true)}><Plus size={16} /> Tambah Pelanggan</button>
      </div>

      {notice && (
        <div role="status" style={{ background: "var(--workshop-lt)", color: "var(--workshop)", padding: "10px 14px", borderRadius: 6, fontSize: 13.5, marginBottom: 14, display: "flex", justifyContent: "space-between", gap: 12 }}>
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} style={{ background: "none", border: "none", color: "inherit", fontWeight: 600, cursor: "pointer" }}>Tutup</button>
        </div>
      )}
      {actionError && (
        <div role="alert" style={{ background: "var(--hazard-light)", color: "var(--hazard-ink)", padding: "10px 14px", borderRadius: 6, fontSize: 13.5, marginBottom: 14 }}>
          {actionError}
        </div>
      )}

      <div style={{ display: "flex", gap: 8, marginBottom: 16, flexWrap: "wrap", alignItems: "center" }}>
        {chips.map((chip) => (
          <button key={chip.key} type="button" onClick={() => setFilter(chip.key)} aria-pressed={filter === chip.key}
            className={filter === chip.key ? "btn-rust" : "btn-ghost"}
            style={{ fontSize: 13, display: "inline-flex", alignItems: "center", gap: 6 }}>
            {chip.icon}{chip.label}
          </button>
        ))}
        <div style={{ position: "relative", flex: "1 1 260px", maxWidth: 340, marginLeft: "auto" }}>
          <Search size={15} aria-hidden="true" style={{ position: "absolute", left: 12, top: "50%", transform: "translateY(-50%)", color: "var(--steel)", pointerEvents: "none" }} />
          <input className="input" type="search" aria-label="Cari pelanggan atau kendaraan" style={{ paddingLeft: 34 }}
            placeholder="Cari nama, plat, atau telepon…" value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
      </div>

      <div className="card" style={{ padding: 0, overflowX: "auto" }}>
        {loadFailed ? (
          <div style={{ padding: 32, textAlign: "center", color: "var(--danger)" }}>
            Daftar gagal dimuat.{" "}
            <button type="button" className="btn-ghost" onClick={load} style={{ fontSize: 13 }}>Coba lagi</button>
          </div>
        ) : customers === null ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--steel)" }}><Loader2 size={18} style={{ animation: "spin 1s linear infinite" }} /></div>
        ) : (
          <table className="data-table" style={{ minWidth: 820 }}>
            <thead>
              <tr>
                <th scope="col" style={{ width: "24%" }}>Pelanggan / Plat</th>
                <th scope="col" style={{ width: "24%" }}>Merek &amp; Model</th>
                <th scope="col" style={{ width: "12%", textAlign: "right" }}>KM Sekarang</th>
                <th scope="col" style={{ width: "13%" }}>Servis Terakhir</th>
                <th scope="col" style={{ width: "15%" }}>Status</th>
                <th scope="col" style={{ width: "12%" }}><span style={{ position: "absolute", left: -9999 }}>Aksi</span></th>
              </tr>
            </thead>
            {rows.map((row) => (
              <CustomerGroup
                key={row.customer.id}
                row={row}
                today={today}
                expanded={expanded.has(row.customer.id)}
                onToggle={() => setExpanded((prev) => {
                  const next = new Set(prev);
                  if (next.has(row.customer.id)) next.delete(row.customer.id); else next.add(row.customer.id);
                  return next;
                })}
                onAddVehicle={() => setAddVehicleFor(row.customer)}
                onDelete={(confirmed) => handleDelete(row.customer, confirmed)}
                confirmingDelete={confirmDeleteId === row.customer.id}
                deleting={deletingId === row.customer.id}
              />
            ))}
            {rows.length === 0 && (
              <tbody>
                <tr><td colSpan={6} style={{ textAlign: "center", padding: 32, color: "var(--steel)" }}>{emptyMessage}</td></tr>
              </tbody>
            )}
          </table>
        )}
      </div>
      <p style={{ fontSize: 12.5, color: "var(--steel)", marginTop: 10 }}>
        Klik nama untuk detail pelanggan, klik plat untuk detail kendaraan.
      </p>

      {showAdd && (
        <AddCustomerModal
          onClose={() => setShowAdd(false)}
          onCreated={(customer, vehicle) => {
            setNotice(vehicle ? `${customer.name} dan ${vehicle.plate_number} tersimpan.` : `${customer.name} tersimpan.`);
            load();
          }}
        />
      )}
      {addVehicleFor && (
        <AddVehicleModal
          owner={{ id: addVehicleFor.id, name: addVehicleFor.name, vehicleCount: addVehicleFor.vehicles.length }}
          onClose={() => setAddVehicleFor(null)}
          onCreated={(vehicle) => {
            setNotice(`${vehicle.plate_number} ditambahkan ke ${addVehicleFor.name}.`);
            load();
          }}
        />
      )}
    </div>
  );
}

export default function CustomersVehiclesPage() {
  // useSearchParams needs a Suspense boundary in a static export.
  return (
    <Suspense fallback={<div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)" }}><Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> Memuat…</div>}>
      <CustomersVehiclesContent />
    </Suspense>
  );
}
