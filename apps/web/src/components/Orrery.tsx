import { useEffect, useRef } from "react";
import {
  BoxGeometry,
  Color,
  DirectionalLight,
  Group,
  InstancedMesh,
  Mesh,
  MeshPhysicalMaterial,
  MeshStandardMaterial,
  Object3D,
  PerspectiveCamera,
  PlaneGeometry,
  PMREMGenerator,
  Scene,
  ShaderMaterial,
  SphereGeometry,
  TorusGeometry,
  WebGLRenderer,
} from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";

/** The evening sky: two warped colour fields and a sun, fading into the page at the bottom edge. */
function evening() {
  const css = getComputedStyle(document.documentElement);
  const color = (name: string) => ({ value: new Color(css.getPropertyValue(name).trim()) });
  const sky = new Mesh(
    new PlaneGeometry(2, 2),
    new ShaderMaterial({
      depthWrite: false,
      uniforms: {
        time: { value: 0 },
        aspect: { value: 1 },
        spot: { value: [0.5, 0.6, 1] },
        paper: color("--paper"),
        blue: color("--sky"),
        peach: color("--peach"),
        sun: color("--sun"),
      },
      vertexShader: "varying vec2 at; void main() { at = uv; gl_Position = vec4(position.xy, 1., 1.); }",
      fragmentShader: /* glsl */ `
        uniform float time, aspect; uniform vec3 spot, paper, blue, peach, sun; varying vec2 at;
        void main() {
          vec2 p = vec2(at.x * aspect, at.y), q = p * 1.25;
          for (float i = 1.; i < 5.; i++) {
            q.x += .5 / i * cos(i * 1.7 * q.y + time);
            q.y += .5 / i * cos(i * 1.3 * q.x + time * .8);
          }
          vec3 c = mix(paper, blue, smoothstep(.3, 1., .5 + .5 * sin(q.x + q.y)));
          c = mix(c, peach, smoothstep(.35, 1., .5 + .5 * sin(q.x * 1.3 - q.y + 1.5)) * .9);
          float d = distance(p, vec2(spot.x * aspect, spot.y)) * spot.z;
          c = mix(c, peach, exp(-d * 3.6) * .9);
          c = mix(c, sun, smoothstep(.235, .225, d));
          c = mix(paper, c, smoothstep(0., .28, at.y));
          gl_FragColor = vec4(c, 1.);
          #include <colorspace_fragment>
        }`,
    }),
  );
  sky.frustumCulled = false;
  sky.renderOrder = -1;
  return sky;
}

/** A clear glass sphere inside three rings. The outer ring is a 24-hour dial with its bead at 20:00. */
function build() {
  const glass = new MeshPhysicalMaterial({
    transmission: 1,
    thickness: 1.6,
    ior: 1.32,
    roughness: 0.03,
    dispersion: 4,
    iridescence: 0.7,
    iridescenceIOR: 1.25,
    clearcoat: 1,
    attenuationColor: "#c9d6ff",
    attenuationDistance: 5,
  });
  const gold = new MeshStandardMaterial({ color: "#f0a262", metalness: 1, roughness: 0.18 });
  const cobalt = new MeshPhysicalMaterial({ color: "#2f4bd6", roughness: 0.2, clearcoat: 1 });
  const model = new Group();
  const sphere = new Mesh(new SphereGeometry(1, 96, 64), glass);
  model.add(sphere);

  const rings = [
    { r: 1.24, tube: 0.014, tilt: [1.25, 0.35], speed: 0.22, skin: gold },
    { r: 1.46, tube: 0.02, tilt: [1.75, -0.5], speed: -0.15, skin: cobalt },
    { r: 1.76, tube: 0.055, tilt: [1.32, -0.12], speed: 0.05, skin: glass },
  ].map(({ r, tube, tilt, speed, skin }, i) => {
    const frame = new Group();
    frame.rotation.set(tilt[0], tilt[1], 0);
    const ring = new Group();
    ring.add(new Mesh(new TorusGeometry(r, tube, 24, 220), skin));
    const bead = new Mesh(new SphereGeometry(i === 2 ? 0.1 : 0.055, 32, 24), i === 0 ? cobalt : gold);
    const at = Math.PI / 2 - (20 / 24) * Math.PI * 2;
    bead.position.set(Math.cos(at) * r, Math.sin(at) * r, 0);
    ring.add(bead);
    if (i === 2) {
      const ticks = new InstancedMesh(new BoxGeometry(0.1, 0.014, 0.014), cobalt, 24);
      const spot = new Object3D();
      for (let h = 0; h < 24; h++) {
        const a = (h / 24) * Math.PI * 2;
        spot.position.set(Math.cos(a) * (r - 0.13), Math.sin(a) * (r - 0.13), 0);
        spot.rotation.z = a;
        spot.scale.x = h % 6 ? 0.6 : 1.3;
        spot.updateMatrix();
        ticks.setMatrixAt(h, spot.matrix);
      }
      ring.add(ticks);
    }
    frame.add(ring);
    model.add(frame);
    return { ring, speed };
  });
  return { model, rings, glass };
}

/** Decorative 3D sky for the landing page. Without hardware WebGL the CSS sunset behind it is what people see. */
export default function Orrery({ paused }: { paused: boolean }) {
  const host = useRef<HTMLDivElement>(null);
  const still = useRef(paused);
  const wake = useRef<() => void>(undefined);

  useEffect(() => {
    const el = host.current!;
    // Without a real graphics card, compiling the glass alone would block the sign-in form for seconds.
    const probe = document
      .createElement("canvas")
      .getContext("webgl2", { failIfMajorPerformanceCaveat: true });
    if (!probe) return;
    const card = probe.getExtension("WEBGL_debug_renderer_info");
    const name = String(probe.getParameter(card?.UNMASKED_RENDERER_WEBGL ?? probe.RENDERER));
    probe.getExtension("WEBGL_lose_context")?.loseContext();
    if (/swiftshader|llvmpipe|basic render/i.test(name)) return; // some browsers do not report the caveat
    let renderer: WebGLRenderer;
    try {
      renderer = new WebGLRenderer({ antialias: true });
    } catch {
      return;
    }
    renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
    renderer.transmissionResolutionScale = 0.6; // what the glass bends may be softer than the page

    const scene = new Scene();
    const pmrem = new PMREMGenerator(renderer);
    const room = new RoomEnvironment();
    const env = pmrem.fromScene(room, 0.04);
    scene.environment = env.texture;
    scene.environmentIntensity = 0.8;
    const key = new DirectionalLight("#ffe9cf", 2.2);
    key.position.set(-3, 4, 4);
    const rim = new DirectionalLight("#9fb4ff", 2);
    rim.position.set(4, -1, -3);
    const camera = new PerspectiveCamera(32, 1, 0.1, 20);
    camera.position.z = 7;
    const { model, rings, glass } = build();
    const sky = evening();
    scene.add(key, rim, sky, model);

    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    const aim = { x: 0, y: 0 };
    let frame = 0;
    let last = 0;
    let visible = false;
    // A slow graphics card must not make the sign-in form slow: fewer pixels, then plain glass, then a still picture.
    let late = 0;
    const savings = [
      () => renderer.setPixelRatio(0.75),
      () => {
        glass.transmission = 0;
        glass.transparent = true;
        glass.opacity = 0.35;
        glass.needsUpdate = true;
      },
      () => (visible = false),
    ];
    const draw = (now: number) => {
      const gap = now - last;
      const dt = Math.min(gap / 1000, 0.05);
      last = now;
      late = Math.max(0, late + Math.min(gap, 140) - 40);
      if (late > 500) {
        late = 0;
        savings.shift()?.();
      }
      sky.material.uniforms.time.value += dt * 0.12;
      for (const { ring, speed } of rings) ring.rotation.z += dt * speed;
      const ease = 1 - Math.exp(-dt * 4);
      model.rotation.y += (aim.x * 0.45 - model.rotation.y) * ease;
      model.rotation.x += (aim.y * 0.3 + scrollY * 0.0009 - model.rotation.x) * ease;
      renderer.render(scene, camera);
      frame = moving() ? requestAnimationFrame(draw) : 0;
    };
    const moving = () => visible && !still.current && !reduced.matches && !document.hidden;
    const start = () => {
      if (!frame && moving()) {
        last = performance.now();
        frame = requestAnimationFrame(draw);
      }
    };
    wake.current = start;

    const resize = new ResizeObserver(() => {
      renderer.setSize(el.clientWidth, el.clientHeight);
      camera.aspect = el.clientWidth / Math.max(el.clientHeight, 1);
      camera.updateProjectionMatrix();
      // Beside the headline on wide screens, in the upper right corner on narrow ones.
      const wide = camera.aspect > 1.1;
      const [x, y] = wide ? [0.61, 0.7] : [0.86, 0.84];
      const half = Math.tan((camera.fov * Math.PI) / 360) * camera.position.z;
      model.position.set((x * 2 - 1) * half * camera.aspect, (y * 2 - 1) * half, 0);
      model.scale.setScalar(wide ? 0.68 : 0.42);
      sky.material.uniforms.aspect.value = camera.aspect;
      sky.material.uniforms.spot.value = wide ? [x + 0.06, y + 0.08, 1] : [x, y + 0.02, 1.9];
      renderer.render(scene, camera); // also the only frame when motion is reduced
    });
    const watch = new IntersectionObserver(([e]) => {
      visible = e.isIntersecting && savings.length > 0;
      start();
    });
    // The CSS sunset stays until the shaders are ready, so compiling them does not freeze the page.
    let gone = false;
    void renderer.compileAsync(scene, camera).then(() => {
      if (gone) return;
      el.append(renderer.domElement);
      resize.observe(el);
      watch.observe(el);
    });
    const point = (e: PointerEvent) => {
      aim.x = (e.clientX / innerWidth) * 2 - 1;
      aim.y = (e.clientY / innerHeight) * 2 - 1;
    };
    window.addEventListener("pointermove", point, { passive: true });
    document.addEventListener("visibilitychange", start);
    reduced.addEventListener("change", start);

    return () => {
      gone = true;
      cancelAnimationFrame(frame);
      resize.disconnect();
      watch.disconnect();
      window.removeEventListener("pointermove", point);
      document.removeEventListener("visibilitychange", start);
      reduced.removeEventListener("change", start);
      scene.traverse((o) => {
        if (o instanceof Mesh) {
          o.geometry.dispose();
          o.material.dispose();
        }
      });
      room.dispose();
      env.dispose();
      pmrem.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, []);

  useEffect(() => {
    still.current = paused;
    wake.current?.();
  }, [paused]);

  return <div ref={host} className="orrery" aria-hidden="true" />;
}
