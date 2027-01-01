#version 440
// The HUD's neural orb: a noise-warped sphere of glowing grains with faint veins and a hot
// core, all in the accent colour. Original work for NEXUS.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float time;      // seconds, already scaled by how lively the state is
    float level;     // 0..1 voice level
    float energy;    // 0 calm .. 1 churning (thinking)
    float boot;      // 0..1 start-up
    vec4 tint;       // accent colour
};

float hash31(vec3 p) {
    p = fract(p * 0.1031);
    p += dot(p, p.zyx + 31.32);
    return fract((p.x + p.y) * p.z);
}
float hash21(vec2 p) {
    vec3 q = fract(vec3(p.xyx) * 0.1031);
    q += dot(q, q.yzx + 33.33);
    return fract((q.x + q.y) * q.z);
}
float noise3(vec3 p) {
    vec3 i = floor(p), f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    float a = mix(mix(hash31(i), hash31(i + vec3(1, 0, 0)), f.x),
                  mix(hash31(i + vec3(0, 1, 0)), hash31(i + vec3(1, 1, 0)), f.x), f.y);
    float b = mix(mix(hash31(i + vec3(0, 0, 1)), hash31(i + vec3(1, 0, 1)), f.x),
                  mix(hash31(i + vec3(0, 1, 1)), hash31(i + vec3(1, 1, 1)), f.x), f.y);
    return mix(a, b, f.z);
}
float fbm(vec3 p) {
    float s = 0.0, a = 0.5;
    for (int k = 0; k < 4; k++) { s += a * noise3(p); p = p * 2.03 + 11.7; a *= 0.5; }
    return s;
}
// sparse glowing grains on a jittered grid; returns brightness
float grains(vec2 g, float t, float density) {
    vec2 c = floor(g), f = fract(g);
    float h = hash21(c);
    if (h > density) return 0.0;
    vec2 at = vec2(hash21(c + 17.0), hash21(c + 43.0)) * 0.8 + 0.1;
    float d = length(f - at);
    float tw = 0.55 + 0.45 * sin(t * (1.5 + 3.0 * h) + h * 40.0);
    return smoothstep(0.22, 0.0, d) * tw * (0.4 + 0.6 * fract(h * 7.13));
}

void main() {
    vec2 p = qt_TexCoord0 * 2.0 - 1.0;
    float r = length(p);
    float ang = atan(p.y, p.x);
    float t = time;

    // a blob, not a ball: the rim breathes with noise, swells with the voice
    float wob = fbm(vec3(cos(ang) * 1.4, sin(ang) * 1.4, t * 0.22));
    float R = 0.64 * (0.9 + (wob - 0.5) * (0.35 + 0.35 * energy) + 0.14 * level) * (0.6 + 0.4 * boot);
    float inside = smoothstep(R, R * 0.7, r);
    float halo = exp(-max(r - R, 0.0) * 9.0);

    // a point on the (turning) sphere, for depth and the veins
    float z = sqrt(max(0.0, 1.0 - (r / R) * (r / R)));
    float yaw = t * 0.18;
    vec3 q = vec3(p / R, z);
    q = vec3(q.x * cos(yaw) - q.z * sin(yaw), q.y, q.x * sin(yaw) + q.z * cos(yaw));

    // swirling flow the grains ride on
    vec2 flow = vec2(fbm(vec3(p * 2.2, t * 0.15)), fbm(vec3(p * 2.2 + 5.2, t * 0.15))) - 0.5;
    vec2 pf = p + flow * (0.10 + 0.12 * energy);

    float body = inside * (0.18 + 0.55 * z);
    // a web of thin filaments: two ridged-noise layers, the second finer
    vec3 vt = vec3(0.0, 0.0, t * (0.25 + 0.5 * energy));
    float v1 = pow(1.0 - abs(2.0 * noise3(q * 4.2 + vt) - 1.0), 28.0);
    float v2 = pow(1.0 - abs(2.0 * noise3(q * 8.5 - vt * 1.3 + 4.0) - 1.0), 36.0);
    float vein = (v1 + 0.6 * v2) * inside * (0.35 + 0.65 * z);
    float cloud = fbm(q * 2.0 + t * 0.08) * inside;

    float fine = grains(pf * 230.0, t, 0.8) + grains(pf * 140.0 + 3.1, t * 1.3, 0.55)
               + 0.8 * grains(pf * 90.0 + 9.4, t * 0.9, 0.3);
    float dust = grains(pf * 110.0 + 7.7, t * 0.8, 0.18);

    vec2 cc = vec2(sin(t * 0.37), cos(t * 0.29)) * 0.06 * R;
    float core = exp(-dot(p - cc, p - cc) / (R * R) * (6.0 - 2.0 * level));

    vec3 a = tint.rgb;
    vec3 hot = mix(a, vec3(1.0, 0.96, 0.9), 0.75);
    vec3 deep = a * a;                           // the accent, richer, for the body
    vec3 col = deep * body * 0.7
             + a * cloud * cloud * 0.9
             + mix(a, hot, 0.5) * vein * (0.35 + 0.6 * energy + 0.4 * level)
             + mix(a, hot, 0.45) * fine * (inside * (0.6 + 1.3 * z) + halo * 0.25)
             + a * dust * halo * 0.9 * (1.0 - inside)
             + hot * core * (0.6 + 0.9 * level)
             + a * halo * 0.12;
    col = 1.0 - exp(-col * 1.15);                // soft bloom into white, never clips
    // a dark halo behind it, so it glows on any wallpaper
    float shade = smoothstep(R * 1.55, R * 0.7, r) * 0.55;
    float alpha = max(max(col.r, max(col.g, col.b)), shade);
    fragColor = vec4(col, alpha) * qt_Opacity * boot;
}
