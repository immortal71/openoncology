"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { Environment, Lightformer, OrbitControls } from "@react-three/drei";
import { EffectComposer, N8AO } from "@react-three/postprocessing";
import { Link2 } from "lucide-react";
import { THREAD_X } from "@/components/atlas/proof-constants";
import * as THREE from "three";

type Vec = [number, number, number];
type Atom = { s: number; e: string; p: Vec };
type CysAtom = { n: string; e: string; p: Vec };
type Ligand = { atoms: Atom[]; bonds: [number, number][]; cys: CysAtom[] };
type Res = { i: number; p: Vec; g: Vec; s: "H" | "E" | "C" };
type Structure = { res: Res[]; sotorasib: Ligand; adagrasib: Ligand };

export type DrugKey = "sotorasib" | "adagrasib";
export type Lens = { from: string; to: string; pos: string; hgvs: string };

export type Look = "lavender" | "ink" | "duotone" | "night";

type Palette = { bg: string; ink: string; carbon: string; bond: string; muted: string; ss: { C: THREE.Color; H: THREE.Color; E: THREE.Color }; pocket: THREE.Color; ao: string; hemi: [string, string]; labelBg: string; labelText: string };

const c = (h: string) => new THREE.Color(h);
const PALETTES: Record<Look, Palette> = {
  lavender: { bg: "#F7F5F0", ink: "#24212B", carbon: "#6B52A3", bond: "#8F79C6", muted: "#625E68", ss: { C: c("#DDD4F5"), H: c("#C0AFEB"), E: c("#A08CD8") }, pocket: c("#6B52A3"), ao: "#6A5A9A", hemi: ["#FFFFFF", "#D9D0EE"], labelBg: "rgba(247,245,240,0.9)", labelText: "#24212B" },
  ink: { bg: "#F7F5F0", ink: "#24212B", carbon: "#69518C", bond: "#8F79C6", muted: "#625E68", ss: { C: c("#C9C5D2"), H: c("#8F8A9C"), E: c("#56515F") }, pocket: c("#24212B"), ao: "#3A3548", hemi: ["#FFFFFF", "#DCD8E4"], labelBg: "rgba(247,245,240,0.9)", labelText: "#24212B" },
  duotone: { bg: "#F7F5F0", ink: "#24212B", carbon: "#24212B", bond: "#4A4556", muted: "#625E68", ss: { C: c("#E6E0F4"), H: c("#BBA9E8"), E: c("#69518C") }, pocket: c("#25202F"), ao: "#5B4A86", hemi: ["#FFFFFF", "#D9D0EE"], labelBg: "rgba(247,245,240,0.9)", labelText: "#24212B" },
  night: { bg: "#25202F", ink: "#B9A8EC", carbon: "#F7F5F0", bond: "#CFC6E4", muted: "#A59FB3", ss: { C: c("#6E6285"), H: c("#A995D8"), E: c("#DCD2F7") }, pocket: c("#F4F0FF"), ao: "#0F0C16", hemi: ["#DCD2F7", "#2B2638"], labelBg: "rgba(37,32,47,0.92)", labelText: "#F2EFF7" },
};
const elementColor = (p: Palette, el: string) => ({ C: p.carbon, N: p.ink, O: p.ink, F: p.muted, CL: p.muted, S: p.ink })[el.toUpperCase() as "C"] ?? p.carbon;
const ATOM_R = 0.46;
const BOND_R = 0.25;
const UP = new THREE.Vector3(0, 1, 0);

const PROFILE = { C: { w: 0.34, h: 0.34 }, H: { w: 1.25, h: 0.24 }, E: { w: 1.05, h: 0.22 } };
const SUB = 12;
const SIDES = 16;

const smooth = (t: number) => t * t * (3 - 2 * t);

function pocketWeights(res: Res[], ligands: Ligand[]): number[] {
  return res.map((r) => {
    let d = Infinity;
    for (const l of ligands) for (const a of l.atoms) d = Math.min(d, Math.hypot(a.p[0] - r.p[0], a.p[1] - r.p[1], a.p[2] - r.p[2]));
    return Math.min(Math.max(1 - (d - 5) / 8, 0), 1);
  });
}

function buildRibbon(res: Res[], weights: number[], pal: Palette): THREE.BufferGeometry {
  const n = res.length;
  const pts = res.map((r) => new THREE.Vector3(...r.p));
  const curve = new THREE.CatmullRomCurve3(pts, false, "centripetal");
  const guides: THREE.Vector3[] = [];
  res.forEach((r, k) => {
    const g = new THREE.Vector3(...r.g);
    if (k > 0 && g.dot(guides[k - 1]) < 0) g.negate();
    guides.push(g);
  });
  const smoothed = guides.map((g, k) => {
    const a = guides[Math.max(k - 1, 0)];
    const b = guides[Math.min(k + 1, n - 1)];
    return g.clone().multiplyScalar(2).add(a).add(b).normalize();
  });
  const isArrow = (k: number) => res[k].s === "E" && (k === n - 1 || res[k + 1].s !== "E");

  const total = (n - 1) * SUB;
  const positions: number[] = [];
  const colors: number[] = [];
  const color = new THREE.Color();
  const T = new THREE.Vector3();
  const N = new THREE.Vector3();
  const B = new THREE.Vector3();
  const P = new THREE.Vector3();

  for (let s = 0; s <= total; s++) {
    const u = s / SUB;
    const k = Math.min(Math.floor(u), n - 2);
    const f = u - k;
    const t = Math.min(u / (n - 1), 1);
    curve.getPoint(t, P);
    curve.getTangent(t, T);
    const g = smoothed[k].clone().lerp(smoothed[k + 1], smooth(f));
    N.copy(g).addScaledVector(T, -g.dot(T)).normalize();
    B.crossVectors(T, N).normalize();

    const a = PROFILE[res[k].s];
    const b = PROFILE[res[k + 1].s];
    let w = a.w + (b.w - a.w) * smooth(f);
    const h = a.h + (b.h - a.h) * smooth(f);
    if (isArrow(k)) w = 1.9 + (0.08 - 1.9) * f;

    color.copy(pal.ss[res[k].s]).lerp(pal.ss[res[k + 1].s], smooth(f));
    color.lerp(pal.pocket, (weights[k] + (weights[k + 1] - weights[k]) * smooth(f)) * 0.8);
    for (let j = 0; j < SIDES; j++) {
      const th = (j / SIDES) * Math.PI * 2;
      const c = Math.cos(th);
      const sn = Math.sin(th);
      positions.push(P.x + N.x * w * c + B.x * h * sn, P.y + N.y * w * c + B.y * h * sn, P.z + N.z * w * c + B.z * h * sn);
      colors.push(color.r, color.g, color.b);
    }
  }

  const index: number[] = [];
  for (let s = 0; s < total; s++) {
    for (let j = 0; j < SIDES; j++) {
      const a = s * SIDES + j;
      const b = s * SIDES + ((j + 1) % SIDES);
      const c = (s + 1) * SIDES + j;
      const d = (s + 1) * SIDES + ((j + 1) % SIDES);
      index.push(a, c, b, b, c, d);
    }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geo.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
  geo.setIndex(index);
  geo.computeVertexNormals();
  return geo;
}

function Bond({ a, b, color, radius = BOND_R }: { a: Vec; b: Vec; color: string; radius?: number }) {
  const { pos, quat, len } = useMemo(() => {
    const va = new THREE.Vector3(...a);
    const vb = new THREE.Vector3(...b);
    const dir = vb.clone().sub(va);
    return { pos: va.clone().add(vb).multiplyScalar(0.5), quat: new THREE.Quaternion().setFromUnitVectors(UP, dir.clone().normalize()), len: dir.length() };
  }, [a, b]);
  return (
    <mesh position={pos} quaternion={quat} scale={[1, len, 1]}>
      <cylinderGeometry args={[radius, radius, 1, 14]} />
      <meshStandardMaterial color={color} roughness={0.4} metalness={0.05} />
    </mesh>
  );
}

function Ribbon({ data, reveal, still, pal, gate }: { data: Structure; reveal: React.MutableRefObject<number>; still: boolean; pal: Palette; gate: React.MutableRefObject<boolean> }) {
  const geometry = useMemo(() => buildRibbon(data.res, pocketWeights(data.res, [data.sotorasib, data.adagrasib]), pal), [data, pal]);
  const count = geometry.index?.count ?? 0;

  useFrame((_, dt) => {
    if (!still && gate.current && reveal.current < 1) reveal.current = Math.min(1, reveal.current + dt / 1.7);
    const e = still ? 1 : 1 - Math.pow(1 - reveal.current, 2.2);
    geometry.setDrawRange(0, Math.max(6, Math.floor((count * e) / 6) * 6));
  });

  return (
    <mesh geometry={geometry}>
      <meshPhysicalMaterial vertexColors roughness={0.55} metalness={0} sheen={1} sheenColor="#FFFFFF" sheenRoughness={0.5} clearcoat={0.15} clearcoatRoughness={0.5} side={THREE.DoubleSide} />
    </mesh>
  );
}

function Drug({ ligand, active, still, reveal, pal }: { ligand: Ligand; active: boolean; still: boolean; reveal: React.MutableRefObject<number>; pal: Palette }) {
  const group = useRef<THREE.Group>(null);
  const scale = useRef(active ? 1 : 0);
  const bySerial = useMemo(() => new Map(ligand.atoms.map((a) => [a.s, a])), [ligand]);
  const sg = ligand.cys.find((a) => a.n === "SG");
  const link = useMemo(() => {
    if (!sg) return null;
    let best: Atom | null = null;
    let bd = Infinity;
    for (const a of ligand.atoms) {
      const d = Math.hypot(a.p[0] - sg.p[0], a.p[1] - sg.p[1], a.p[2] - sg.p[2]);
      if (d < bd) {
        bd = d;
        best = a;
      }
    }
    return bd < 2.2 ? best : null;
  }, [ligand, sg]);
  const origin = sg?.p ?? ligand.atoms[0].p;
  useFrame((_, dt) => {
    const g = group.current;
    if (!g) return;
    const target = active && (still || reveal.current > 0.82) ? 1 : 0;
    scale.current = still ? target : scale.current + (target - scale.current) * (1 - Math.exp(-dt * 11));
    if (Math.abs(scale.current - target) < 0.002) scale.current = target;
    g.visible = scale.current > 0.005;
    g.scale.setScalar(Math.max(scale.current, 0.0001));
  });

  return (
    <group ref={group} visible={active} position={origin}>
      <group position={[-origin[0], -origin[1], -origin[2]]}>
        {ligand.bonds.map(([x, y]) => {
          const a = bySerial.get(x);
          const b = bySerial.get(y);
          return a && b ? <Bond key={`${x}-${y}`} a={a.p} b={b.p} color={pal.bond} /> : null;
        })}
        {ligand.atoms.map((a) => (
          <mesh key={a.s} position={a.p}>
            <sphereGeometry args={[a.e.toUpperCase() === "CL" ? ATOM_R * 1.25 : ATOM_R, 24, 18]} />
            <meshStandardMaterial color={elementColor(pal, a.e)} roughness={0.32} metalness={0.05} />
          </mesh>
        ))}
        {ligand.cys.map((a) => (
          <mesh key={a.n} position={a.p}>
            <sphereGeometry args={[a.n === "SG" ? ATOM_R * 1.2 : ATOM_R * 0.8, 24, 18]} />
            <meshStandardMaterial color={pal.ink} roughness={0.3} />
          </mesh>
        ))}
        {ligand.cys.length === 3 && (
          <>
            <Bond a={ligand.cys[0].p} b={ligand.cys[1].p} color={pal.ink} />
            <Bond a={ligand.cys[1].p} b={ligand.cys[2].p} color={pal.ink} />
          </>
        )}
        {sg && link && <Bond a={sg.p} b={link.p} color={pal.ink} radius={BOND_R * 1.3} />}
      </group>
    </group>
  );
}

function Scene({ data, drug, still, label, pal, threads, anchor, pointer, onHover, strand, bead, ripple, drawn, gate }: { data: Structure; drug: DrugKey; still: boolean; label: React.RefObject<HTMLSpanElement | null>; pal: Palette; threads: boolean; anchor: React.RefObject<HTMLDivElement | null>; pointer: React.MutableRefObject<[number, number] | null>; onHover: (v: boolean) => void; strand: React.RefObject<SVGPathElement | null>; bead: React.RefObject<SVGCircleElement | null>; ripple: React.RefObject<SVGCircleElement | null>; drawn: React.MutableRefObject<boolean>; gate: React.MutableRefObject<boolean> }) {
  const center = useMemo(() => {
    const sg = data.sotorasib.cys.find((a) => a.n === "SG")!.p;
    const lig = data.sotorasib.atoms;
    const c = lig.reduce((s, a) => [s[0] + a.p[0], s[1] + a.p[1], s[2] + a.p[2]], [0, 0, 0]).map((v) => v / lig.length) as Vec;
    const bs = [(sg[0] + c[0]) / 2, (sg[1] + c[1]) / 2, (sg[2] + c[2]) / 2];
    const n = data.res.length;
    const pc = data.res.reduce((a, r) => [a[0] + r.p[0] / n, a[1] + r.p[1] / n, a[2] + r.p[2] / n], [0, 0, 0]);
    return [0.5 * bs[0] + 0.5 * pc[0], 0.5 * bs[1] + 0.5 * pc[1], 0.5 * bs[2] + 0.5 * pc[2]] as Vec;
  }, [data]);
  const world = useMemo(() => new THREE.Vector3(), []);
  const reveal = useRef(still ? 1 : 0);
  const { camera } = useThree();

  useEffect(() => {
    const lig = data.sotorasib.atoms;
    const lc = lig.reduce((a, x) => [a[0] + x.p[0], a[1] + x.p[1], a[2] + x.p[2]], [0, 0, 0]).map((v) => v / lig.length);
    const pc = data.res.reduce((a, r) => [a[0] + r.p[0], a[1] + r.p[1], a[2] + r.p[2]], [0, 0, 0]).map((v) => v / data.res.length);
    const dir = new THREE.Vector3(lc[0] - pc[0], lc[1] - pc[1], lc[2] - pc[2]).normalize();
    camera.position.copy(dir.multiplyScalar(84)).add(new THREE.Vector3(0, 6, 0));
    camera.lookAt(0, 0, 0);
  }, [camera, data]);

  const hoverState = useRef(false);
  const key = useRef<THREE.DirectionalLight>(null);
  const rim = useRef<THREE.DirectionalLight>(null);

  useFrame(({ size, clock }) => {
    const c = camera.position;
    key.current?.position.set(c.x + 22, c.y + 30, c.z + 8);
    rim.current?.position.set(-c.x - 20, -c.y + 10, -c.z);
    const el = label.current;
    if (!el) return;
    const sg = data[drug].cys.find((a) => a.n === "SG")!.p;
    world.set(sg[0] - center[0], sg[1] - center[1], sg[2] - center[2]).project(camera);
    const x = (world.x * 0.5 + 0.5) * size.width;
    const y = (-world.y * 0.5 + 0.5) * size.height;
    el.style.transform = `translate(${x + 14}px, ${y - 30}px)`;
    el.style.opacity = still || reveal.current > 0.82 ? "1" : "0";
    const an = anchor.current;
    if (an) {
      const ax = Math.min(Math.max(x, 40), size.width - 214);
      an.style.transform = `translate(${ax}px, ${y}px)`;
      an.style.opacity = "1";
    }
    const p = pointer.current;
    let near = false;
    if (p) {
      const lig = data[drug];
      for (let i = 0; i < lig.atoms.length && !near; i++) {
        const a = lig.atoms[i].p;
        world.set(a[0] - center[0], a[1] - center[1], a[2] - center[2]).project(camera);
        const px = (world.x * 0.5 + 0.5) * size.width;
        const py = (-world.y * 0.5 + 0.5) * size.height;
        if (Math.hypot(px - p[0], py - p[1]) < 26) near = true;
      }
    }
    if (near !== hoverState.current) {
      hoverState.current = near;
      onHover(near);
    }
    const sp = strand.current;
    if (sp && threads) {
      const mx = size.width * THREAD_X;
      sp.setAttribute("d", `M${mx.toFixed(1)} -6 C${mx.toFixed(1)} ${(y * 0.5).toFixed(1)} ${x.toFixed(1)} ${(y * 0.4).toFixed(1)} ${x.toFixed(1)} ${y.toFixed(1)}`);
      const bd = bead.current;
      const rp = ripple.current;
      if (bd && rp) {
        if (still || !drawn.current) {
          bd.style.opacity = "0";
          rp.style.opacity = "0";
        } else {
          const ph = (clock.elapsedTime % 3.8) / 3.8;
          const move = 0.68;
          if (ph < move) {
            const u = ph / move;
            const pt = sp.getPointAtLength(sp.getTotalLength() * u * u * (3 - 2 * u));
            bd.setAttribute("cx", pt.x.toFixed(1));
            bd.setAttribute("cy", pt.y.toFixed(1));
            bd.style.opacity = "1";
            rp.style.opacity = "0";
          } else {
            const k = (ph - move) / (1 - move);
            bd.style.opacity = "0";
            rp.setAttribute("cx", x.toFixed(1));
            rp.setAttribute("cy", y.toFixed(1));
            rp.setAttribute("r", String(4 + k * 20));
            rp.style.opacity = String(0.7 * (1 - k));
          }
        }
      }
    }
    el.style.transition = "opacity 140ms ease-out";
    el.style.opacity = hoverState.current || (!still && reveal.current <= 0.82) ? "0" : "1";
  });

  return (
    <>
      <color attach="background" args={[pal.bg]} />
      <fog attach="fog" args={[pal.bg, 95, 190]} />
      <hemisphereLight args={[pal.hemi[0], pal.hemi[1], 1.1]} />
      <directionalLight ref={key} position={[40, 60, 50]} intensity={1.9} />
      <directionalLight ref={rim} position={[-50, 10, -30]} intensity={0.6} color="#DCD2F7" />
      <Environment resolution={128}>
        <Lightformer form="rect" intensity={2.2} position={[0, 6, 6]} scale={[14, 6, 1]} />
        <Lightformer form="rect" intensity={1.2} position={[-8, 0, 2]} scale={[2, 10, 1]} />
        <Lightformer form="rect" intensity={0.8} position={[8, -2, 4]} scale={[2, 8, 1]} />
      </Environment>
      <group position={[-center[0], -center[1], -center[2]]}>
        <Ribbon data={data} reveal={reveal} still={still} pal={pal} gate={gate} />
        <Drug ligand={data.sotorasib} active={drug === "sotorasib"} still={still} reveal={reveal} pal={pal} />
        <Drug ligand={data.adagrasib} active={drug === "adagrasib"} still={still} reveal={reveal} pal={pal} />
      </group>
      <OrbitControls enableZoom={false} enablePan={false} enableDamping autoRotate={!still} autoRotateSpeed={0.7} minPolarAngle={Math.PI * 0.2} maxPolarAngle={Math.PI * 0.8} />
      <EffectComposer multisampling={4}>
        <N8AO aoRadius={3.5} distanceFalloff={1} intensity={1.7} color={pal.ao} quality="medium" />
      </EffectComposer>
    </>
  );
}

const AMINO: Record<string, [string, string]> = {
  Ala: ["A", "Alanine"],
  Arg: ["R", "Arginine"],
  Asn: ["N", "Asparagine"],
  Asp: ["D", "Aspartate"],
  Cys: ["C", "Cysteine"],
  Gln: ["Q", "Glutamine"],
  Glu: ["E", "Glutamate"],
  Gly: ["G", "Glycine"],
  His: ["H", "Histidine"],
  Ile: ["I", "Isoleucine"],
  Leu: ["L", "Leucine"],
  Lys: ["K", "Lysine"],
  Met: ["M", "Methionine"],
  Phe: ["F", "Phenylalanine"],
  Pro: ["P", "Proline"],
  Ser: ["S", "Serine"],
  Thr: ["T", "Threonine"],
  Trp: ["W", "Tryptophan"],
  Tyr: ["Y", "Tyrosine"],
  Val: ["V", "Valine"],
};

const EASE_OUT = "cubic-bezier(0.16, 1, 0.3, 1)";

export default function Hero3dScene({ drug, still, label, look = "lavender", threads = false, lens = null, forceShow = false }: { drug: DrugKey; still: boolean; label: string; look?: Look; threads?: boolean; lens?: Lens | null; forceShow?: boolean }) {
  const pal = PALETTES[look];
  const [data, setData] = useState<Structure | null>(null);
  const [near, setNear] = useState(false);
  const [started, setStarted] = useState(false);
  const gate = useRef(false);
  const [hover, setHover] = useState(false);
  const [webgl, setWebgl] = useState<boolean | null>(null);
  const [focus, setFocus] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const tag = useRef<HTMLSpanElement>(null);
  const anchor = useRef<HTMLDivElement>(null);
  const pointer = useRef<[number, number] | null>(null);
  const show = hover || focus || forceShow;
  const strand = useRef<SVGPathElement>(null);
  const bead = useRef<SVGCircleElement>(null);
  const ripple = useRef<SVGCircleElement>(null);
  const drawnRef = useRef(false);
  const [drawn, setDrawn] = useState(false);
  drawnRef.current = drawn;
  const dark = look === "night";
  const from = lens ? (AMINO[lens.from] ?? [lens.from.slice(0, 1), lens.from]) : null;
  const to = lens ? (AMINO[lens.to] ?? [lens.to.slice(0, 1), lens.to]) : null;

  useEffect(() => {
    // Creating the renderer throws where WebGL is off, which took down the whole page.
    let ok = false;
    try {
      const gl = document.createElement("canvas").getContext("webgl2");
      ok = gl !== null;
      gl?.getExtension("WEBGL_lose_context")?.loseContext();
    } catch {
      ok = false;
    }
    setWebgl(ok);
  }, []);

  useEffect(() => {
    if (!near || data) return;
    let live = true;
    fetch("/structures/kras-g12c.json")
      .then((r) => r.json())
      .then((d: Structure) => live && setData(d))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [near, data]);

  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    if (typeof IntersectionObserver === "undefined") {
      setNear(true);
      setStarted(true);
      return;
    }
    const nearIo = new IntersectionObserver(([e]) => setNear(e.isIntersecting), { rootMargin: "700px 0px 700px 0px", threshold: 0 });
    const startIo = new IntersectionObserver(
      ([e]) => {
        if (e.intersectionRatio >= 0.3) {
          setStarted(true);
          startIo.disconnect();
        }
      },
      { rootMargin: "0px 0px -25% 0px", threshold: [0, 0.3, 0.6] },
    );
    nearIo.observe(el);
    startIo.observe(el);
    return () => {
      nearIo.disconnect();
      startIo.disconnect();
    };
  }, []);

  useEffect(() => {
    if (!started) return;
    const d = window.setTimeout(() => setDrawn(true), 0);
    const g = window.setTimeout(() => {
      gate.current = true;
    }, still ? 0 : 250);
    return () => {
      window.clearTimeout(d);
      window.clearTimeout(g);
    };
  }, [started, still]);

  const card = dark
    ? { bg: "rgba(43,38,56,0.92)", border: "#3F3850", divider: "#3A3347", chip: "#3F3656", text: "#F2EFF7", muted: "#A8A2B3", shadow: "0 1px 2px rgba(0,0,0,0.3), 0 18px 40px -12px rgba(0,0,0,0.65), inset 0 1px 0 rgba(255,255,255,0.05)" }
    : { bg: "rgba(255,254,251,0.94)", border: "#E4E0E9", divider: "#ECE8F0", chip: "#E9E1FA", text: "#24212B", muted: "#625E68", shadow: "0 1px 2px rgba(36,33,43,0.05), 0 4px 10px -2px rgba(36,33,43,0.06), 0 22px 44px -14px rgba(36,33,43,0.3), inset 0 1px 0 rgba(255,255,255,0.9)" };
  const t = (delay: number) => (still ? "none" : `opacity 260ms ${EASE_OUT} ${delay}ms, transform 360ms ${EASE_OUT} ${delay}ms`);

  return (
    <div
      ref={wrap}
      role="group"
      aria-roledescription="3D structure"
      aria-label={label}
      tabIndex={webgl === false ? undefined : 0}
      onPointerMove={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        pointer.current = [e.clientX - r.left, e.clientY - r.top];
      }}
      onPointerLeave={() => {
        pointer.current = null;
        setHover(false);
      }}
      onFocus={(e) => setFocus(e.currentTarget.matches(":focus-visible"))}
      onBlur={() => setFocus(false)}
      className={`relative h-full w-full touch-none rounded-md outline-none focus-visible:ring-2 focus-visible:ring-[#69518C]/50 ${webgl === false ? "" : hover ? "cursor-pointer" : "cursor-grab active:cursor-grabbing"}`}
    >
      {webgl === false && (
        <p className="absolute inset-0 grid place-items-center px-6 text-center text-[14px]" style={{ color: pal.muted }}>
          The 3D structure needs graphics support that this browser has turned off. The evidence below is unaffected.
        </p>
      )}
      {webgl && data && (
        <Canvas dpr={[1, 2]} camera={{ position: [0, 8, 84], fov: 32, near: 1, far: 400 }} frameloop={started ? (near ? "always" : "never") : "demand"} gl={{ antialias: false }}>
          <Scene data={data} drug={drug} still={still} label={tag} pal={pal} threads={threads} anchor={anchor} pointer={pointer} onHover={setHover} strand={strand} bead={bead} ripple={ripple} drawn={drawnRef} gate={gate} />
        </Canvas>
      )}
      {threads && (
        <svg aria-hidden="true" className="pointer-events-none absolute inset-0 h-full w-full overflow-visible">
          <path ref={strand} fill="none" stroke={pal.carbon} strokeWidth="1.75" strokeLinecap="round" pathLength={1} style={{ strokeDasharray: 1, strokeDashoffset: drawn || still ? 0 : 1, transition: still ? "none" : "stroke-dashoffset 700ms cubic-bezier(0.5,0,0.2,1)" }} />
          <circle ref={bead} r="3.2" fill={pal.bond} style={{ opacity: 0 }} />
          <circle ref={ripple} r="4" fill="none" stroke={pal.carbon} strokeWidth="1.2" style={{ opacity: 0 }} />
        </svg>
      )}
      {lens && from && to && (
        <>
          <span className="sr-only">
            Residue {lens.pos} changes {from[1]} to {to[1]} ({lens.hgvs}).
          </span>
          <div ref={anchor} aria-hidden="true" className="pointer-events-none absolute left-0 top-0 h-0 w-0" style={{ opacity: 0 }}>
            <div
              style={{
                position: "absolute",
                left: -28,
                bottom: 18,
                width: 252,
                borderRadius: 16,
                background: card.bg,
                border: `1px solid ${card.border}`,
                color: card.text,
                boxShadow: card.shadow,
                backdropFilter: "blur(10px)",
                opacity: show ? 1 : 0,
                transform: show ? "translateY(0) scale(1)" : "translateY(10px) scale(0.96)",
                transformOrigin: "28px 100%",
                transition: still ? "none" : show ? `opacity 220ms ${EASE_OUT}, transform 380ms ${EASE_OUT}` : "opacity 140ms ease-in, transform 160ms ease-in",
              }}
            >
              <span style={{ position: "absolute", left: 23, bottom: -6, width: 11, height: 11, background: card.bg, borderRight: `1px solid ${card.border}`, borderBottom: `1px solid ${card.border}`, transform: "rotate(45deg)", borderBottomRightRadius: 3 }} />
              <div style={{ padding: "14px 18px 12px" }}>
                <p style={{ color: card.muted, opacity: show ? 1 : 0, transform: show ? "none" : "translateY(5px)", transition: t(40) }} className="flex items-center gap-1.5 text-[12px] font-medium leading-4">
                  <Link2 aria-hidden="true" size={14} strokeWidth={1.75} style={{ color: pal.carbon }} />
                  Where the drug bonds
                </p>
                <p style={{ opacity: show ? 1 : 0, transform: show ? "none" : "translateY(6px)", transition: t(90) }} className="mt-2 flex items-center text-[32px] font-semibold leading-9 tracking-[-0.03em]">
                  <span style={{ color: card.muted, opacity: 0.8 }}>{from[0]}</span>
                  <span className="px-[1px]">{lens.pos}</span>
                  <span className="relative -ml-0.5 px-2" style={{ color: pal.carbon }}>
                    <span aria-hidden="true" style={{ position: "absolute", inset: "3px 0", borderRadius: 9, background: card.chip, transformOrigin: "left", transform: show ? "scaleX(1)" : "scaleX(0.4)", opacity: show ? 1 : 0, transition: still ? "none" : `transform 460ms ${EASE_OUT} 220ms, opacity 260ms ease-out 220ms` }} />
                    <span className="relative">{to[0]}</span>
                  </span>
                </p>
              </div>
              <div style={{ borderTop: `1px solid ${card.divider}`, padding: "10px 18px 12px", opacity: show ? 1 : 0, transform: show ? "none" : "translateY(6px)", transition: t(150) }} className="flex items-baseline justify-between gap-3">
                <p className="text-[13px] font-medium leading-5">
                  {from[1]} <span style={{ color: card.muted }}>→</span> {to[1]}
                </p>
                <p style={{ color: card.muted }} className="text-[12px] leading-5 tabular-nums">
                  {lens.hgvs}
                </p>
              </div>
            </div>
          </div>
        </>
      )}
      <span ref={tag} aria-hidden="true" style={{ opacity: 0, background: pal.labelBg, color: pal.labelText }} className="pointer-events-none absolute left-0 top-0 whitespace-nowrap rounded-[4px] px-1.5 py-0.5 text-[12px] font-medium">
        Cys12
      </span>
    </div>
  );
}
