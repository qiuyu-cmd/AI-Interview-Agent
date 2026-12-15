export function Wave({ active = false }: { active?: boolean }) {
  return (
    <svg
      className={"wave " + (active ? "motion" : "")}
      viewBox="0 0 500 310"
      aria-hidden="true"
    >
      <defs>
        <radialGradient id="mist">
          <stop stopColor="#3ce5c1" stopOpacity=".36" />
          <stop offset="1" stopColor="#13e0c2" stopOpacity="0" />
        </radialGradient>
        <linearGradient id="line">
          <stop stopColor="#64ecde" stopOpacity=".1" />
          <stop offset=".35" stopColor="#72f7dd" />
          <stop offset=".55" stopColor="#d7ffc2" />
          <stop offset="1" stopColor="#51e4ca" stopOpacity=".16" />
        </linearGradient>
      </defs>
      <ellipse cx="250" cy="156" rx="253" ry="150" fill="url(#mist)" />
      {[...Array(36)].map((_, i) => {
        const d = Array.from({ length: 126 }, (_, x) => {
          const t = (x - 63) / 62;
          const y =
            154 +
            Math.exp(-t * t * 3) *
              (Math.sin(t * 6.9 + i * 0.106) * 68 +
                Math.cos(t * 4 - i * 0.073) * 33 +
                Math.sin(t * 13 - i * 0.04) * 13);
          return (x ? "L" : "M") + x * 4 + " " + y.toFixed(1);
        }).join("");
        return (
          <path
            key={i}
            d={d}
            stroke="url(#line)"
            strokeWidth=".95"
            opacity={0.3 + i * 0.012}
            fill="none"
          />
        );
      })}
      {Array.from({ length: 65 }, (_, i) => (
        <circle
          key={i}
          cx={(i * 109.3) % 500}
          cy={(i * i * 27.3) % 304}
          r={i % 7 === 0 ? 1.4 : 0.75}
          fill="#b6ffe8"
          opacity={0.28 + (i % 5) * 0.1}
        />
      ))}
    </svg>
  );
}
