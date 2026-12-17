// Runtime of a compiled Mutant rig. One header, standard C++17 only, so the same
// code runs inside the Python DLL, the Unreal plugin and, later, an OpenExec plugin.
//
// The rig graph is compiled by mutant_usd/solver.py and flattened by
// mutant_usd/program.py into a list of operations over an array of doubles.
// Every operation here mirrors one function of mutant_usd/nodes.py, ik.py or
// xmath.py and must be kept in step with it (tests/test_native.py compares them).
//
// Matrices are 16 doubles, row vectors (v * M). Angles are radians.
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

namespace mrig {

constexpr double kPi = 3.14159265358979323846;
constexpr double kEps = 1e-12;

// vectors -------------------------------------------------------------------------
struct V3 {
    double x = 0.0, y = 0.0, z = 0.0;
};
inline V3 v3(const double* p) { return {p[0], p[1], p[2]}; }
inline V3 operator+(V3 a, V3 b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
inline V3 operator-(V3 a, V3 b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
inline V3 operator*(V3 a, double s) { return {a.x * s, a.y * s, a.z * s}; }
inline double dot(V3 a, V3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
inline V3 cross(V3 a, V3 b) { return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x}; }
inline double length(V3 a) { return std::sqrt(dot(a, a)); }
inline V3 norm(V3 a, V3 fallback = {}) {
    const double n = length(a);
    return n > kEps ? V3{a.x / n, a.y / n, a.z / n} : fallback;
}
inline V3 perp(V3 a, V3 axis) { return a - axis * dot(a, axis); }
inline double lerp(double a, double b, double w) { return a + (b - a) * w; }
inline V3 lerp(V3 a, V3 b, double w) { return {lerp(a.x, b.x, w), lerp(a.y, b.y, w), lerp(a.z, b.z, w)}; }

// matrices ------------------------------------------------------------------------
struct M4 {
    double m[16] = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1};
    double& operator[](int i) { return m[i]; }
    double operator[](int i) const { return m[i]; }
    V3 row(int i) const { return {m[i * 4], m[i * 4 + 1], m[i * 4 + 2]}; }
};
inline M4 m4(const double* p) {
    M4 r;
    std::memcpy(r.m, p, sizeof(r.m));
    return r;
}
inline M4 rows(V3 x, V3 y, V3 z, V3 t = {}) {
    M4 r;
    const V3 all[4] = {x, y, z, t};
    for (int i = 0; i < 4; ++i) {
        r[i * 4] = all[i].x, r[i * 4 + 1] = all[i].y, r[i * 4 + 2] = all[i].z;
    }
    return r;
}
inline M4 mmul(const M4& a, const M4& b) {
    M4 r;
    for (int i = 0; i < 4; ++i) {
        for (int j = 0; j < 3; ++j) {
            r[i * 4 + j] = a[i * 4] * b[j] + a[i * 4 + 1] * b[4 + j] + a[i * 4 + 2] * b[8 + j] + (i == 3 ? b[12 + j] : 0.0);
        }
    }
    return r;
}
inline M4 minv(const M4& m) {
    const V3 a = m.row(0), b = m.row(1), c = m.row(2);
    const V3 p = cross(b, c), q = cross(c, a), r = cross(a, b);
    const double det = dot(a, p);
    if (std::abs(det) < 1e-300) return {};
    const double s = 1.0 / det;
    M4 n;
    n[0] = p.x * s, n[1] = q.x * s, n[2] = r.x * s;
    n[4] = p.y * s, n[5] = q.y * s, n[6] = r.y * s;
    n[8] = p.z * s, n[9] = q.z * s, n[10] = r.z * s;
    const V3 t = m.row(3);
    for (int j = 0; j < 3; ++j) n[12 + j] = -(t.x * n[j] + t.y * n[4 + j] + t.z * n[8 + j]);
    return n;
}
inline V3 translation(const M4& m) { return m.row(3); }
inline V3 vector(V3 p, const M4& m) { return m.row(0) * p.x + m.row(1) * p.y + m.row(2) * p.z; }
inline V3 point(V3 p, const M4& m) { return vector(p, m) + m.row(3); }
inline bool mirrored(const M4& m) { return dot(cross(m.row(0), m.row(1)), m.row(2)) < 0.0; }
inline M4 ortho(const M4& m) {
    const V3 x = norm(m.row(0)), y = norm(perp(m.row(1), x));
    V3 z = cross(x, y);
    if (dot(z, m.row(2)) < 0.0) z = z * -1.0;
    return rows(x, y, z);
}
inline M4 negate_axes(M4 m) {
    for (int i = 0; i < 12; ++i) m[i] = -m[i];
    return m;
}
inline M4 constraint_rotation(const M4& m) {
    const M4 r = ortho(m);
    return mirrored(r) ? negate_axes(r) : r;
}
inline M4 scaled_rows(const M4& m, V3 s, V3 t) { return rows(m.row(0) * s.x, m.row(1) * s.y, m.row(2) * s.z, t); }

struct Parts {
    V3 scale, shear, trans;             // shear is xy, xz, yz
    M4 rot;
};
inline Parts decompose(const M4& m) {
    V3 x = m.row(0), y = m.row(1), z = m.row(2);
    const double sx = length(x);
    x = norm(x);
    double xy = dot(x, y);
    y = y - x * xy;
    const double sy = length(y);
    y = norm(y);
    xy = sy > kEps ? xy / sy : 0.0;
    double xz = dot(x, z), yz = dot(y, z);
    z = z - x * xz - y * yz;
    double sz = length(z);
    z = norm(z);
    if (sz > kEps) xz /= sz, yz /= sz;
    if (dot(cross(x, y), z) < 0.0) sz = -sz, z = z * -1.0, xz = -xz, yz = -yz;
    return {{sx, sy, sz}, {xy, xz, yz}, m.row(3), rows(x, y, z)};
}
inline M4 compose(V3 scale, const M4& rot, V3 shear, V3 trans) {
    const V3 x = rot.row(0), y = rot.row(1), z = rot.row(2);
    return rows(x * scale.x, (y + x * shear.x) * scale.y, (z + x * shear.y + y * shear.z) * scale.z, trans);
}

// eulers --------------------------------------------------------------------------
constexpr int kOrders[6][3] = {{0, 1, 2}, {1, 2, 0}, {2, 0, 1}, {0, 2, 1}, {1, 0, 2}, {2, 1, 0}};

inline M4 axis_turn(int axis, double angle) {
    const double c = std::cos(angle), s = std::sin(angle);
    M4 m;
    if (axis == 0) m[5] = c, m[6] = s, m[9] = -s, m[10] = c;
    if (axis == 1) m[0] = c, m[2] = -s, m[8] = s, m[10] = c;
    if (axis == 2) m[0] = c, m[1] = s, m[4] = -s, m[5] = c;
    return m;
}
inline M4 euler_matrix(V3 r, int order = 0) {
    if (r.x == 0.0 && r.y == 0.0 && r.z == 0.0) return {};
    const double a[3] = {r.x, r.y, r.z};
    const int* o = kOrders[order];
    return mmul(mmul(axis_turn(o[0], a[o[0]]), axis_turn(o[1], a[o[1]])), axis_turn(o[2], a[o[2]]));
}
inline V3 principal_euler(const M4& m, int order) {
    const int i = kOrders[order][0], j = kOrders[order][1], k = kOrders[order][2];
    const double sign = order < 3 ? 1.0 : -1.0;
    const double s = std::clamp(-sign * m[i * 4 + k], -1.0, 1.0);
    double out[3] = {0.0, 0.0, 0.0};
    if (std::abs(s) < 0.9999999999) {
        out[i] = std::atan2(sign * m[j * 4 + k], m[k * 4 + k]);
        out[k] = std::atan2(sign * m[i * 4 + j], m[i * 4 + i]);
        out[j] = std::atan2(s, std::sqrt(m[i * 4 + i] * m[i * 4 + i] + m[i * 4 + j] * m[i * 4 + j]));
    } else {
        out[i] = std::atan2(-sign * m[k * 4 + j], m[j * 4 + j]);
        out[j] = std::asin(s);
    }
    return {out[0], out[1], out[2]};
}
inline V3 other_euler(V3 r, int order) {
    double a[3] = {r.x, r.y, r.z};
    const int* o = kOrders[order];
    a[o[0]] += kPi, a[o[1]] = kPi - a[o[1]], a[o[2]] += kPi;
    return {a[0], a[1], a[2]};
}
inline double size1(V3 a) { return std::abs(a.x) + std::abs(a.y) + std::abs(a.z); }
inline V3 matrix_euler(const M4& m, int order = 0) {
    const V3 r = principal_euler(m, order), other = other_euler(r, order);
    return size1(other) < size1(r) ? other : r;
}
inline V3 closest_euler(const M4& m, V3 goal, int order) {
    const V3 r = principal_euler(m, order);
    V3 sets[2] = {r, other_euler(r, order)};
    for (V3& s : sets) {
        const auto unwind = [](double a, double b) { return a - 2.0 * kPi * std::nearbyint((a - b) / (2.0 * kPi)); };
        s = {unwind(s.x, goal.x), unwind(s.y, goal.y), unwind(s.z, goal.z)};
    }
    return size1(sets[1] - goal) < size1(sets[0] - goal) ? sets[1] : sets[0];
}

// quaternions ---------------------------------------------------------------------
struct Q4 {
    double x = 0.0, y = 0.0, z = 0.0, w = 1.0;
};
inline M4 quat_matrix(Q4 q) {
    const double n = q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w;
    M4 m;
    if (n < kEps) return m;
    const double s = 2.0 / n;
    const double xx = q.x * q.x * s, yy = q.y * q.y * s, zz = q.z * q.z * s;
    const double xy = q.x * q.y * s, xz = q.x * q.z * s, yz = q.y * q.z * s;
    const double wx = q.w * q.x * s, wy = q.w * q.y * s, wz = q.w * q.z * s;
    m[0] = 1 - yy - zz, m[1] = xy + wz, m[2] = xz - wy;
    m[4] = xy - wz, m[5] = 1 - xx - zz, m[6] = yz + wx;
    m[8] = xz + wy, m[9] = yz - wx, m[10] = 1 - xx - yy;
    return m;
}
inline Q4 matrix_quat(const M4& m) {
    const double a = m[0], e = m[5], i = m[10], t = a + e + i;
    if (t > 0.0) {
        const double s = std::sqrt(t + 1.0) * 2.0;
        return {(m[6] - m[9]) / s, (m[8] - m[2]) / s, (m[1] - m[4]) / s, 0.25 * s};
    }
    if (a > e && a > i) {
        const double s = std::sqrt(1.0 + a - e - i) * 2.0;
        return {0.25 * s, (m[1] + m[4]) / s, (m[2] + m[8]) / s, (m[6] - m[9]) / s};
    }
    if (e > i) {
        const double s = std::sqrt(1.0 + e - a - i) * 2.0;
        return {(m[1] + m[4]) / s, 0.25 * s, (m[6] + m[9]) / s, (m[8] - m[2]) / s};
    }
    const double s = std::sqrt(1.0 + i - a - e) * 2.0;
    return {(m[2] + m[8]) / s, (m[6] + m[9]) / s, 0.25 * s, (m[1] - m[4]) / s};
}
inline Q4 slerp(Q4 a, Q4 b, double t) {
    double d = a.x * b.x + a.y * b.y + a.z * b.z + a.w * b.w;
    if (d < 0.0) b = {-b.x, -b.y, -b.z, -b.w}, d = -d;
    double p = 1.0 - t, q = t;
    if (d <= 0.9999999) {
        const double angle = std::acos(d), s = std::sin(angle);
        p = std::sin((1.0 - t) * angle) / s, q = std::sin(t * angle) / s;
    }
    return {p * a.x + q * b.x, p * a.y + q * b.y, p * a.z + q * b.z, p * a.w + q * b.w};
}
inline Q4 quat_mul(Q4 a, Q4 b) {         // turn a, then b
    return {b.w * a.x + b.x * a.w + b.y * a.z - b.z * a.y, b.w * a.y - b.x * a.z + b.y * a.w + b.z * a.x,
            b.w * a.z + b.x * a.y - b.y * a.x + b.z * a.w, b.w * a.w - b.x * a.x - b.y * a.y - b.z * a.z};
}
inline Q4 euler_quat(V3 angles, int order = 0) {        // with the sign that full turns give it
    const double half[3] = {angles.x * 0.5, angles.y * 0.5, angles.z * 0.5};
    Q4 result;
    for (int axis : kOrders[order]) {
        const double s = std::sin(half[axis]);
        result = quat_mul(result, {axis == 0 ? s : 0.0, axis == 1 ? s : 0.0, axis == 2 ? s : 0.0, std::cos(half[axis])});
    }
    return result;
}
inline M4 axis_angle(V3 axis, double angle) {
    const V3 v = axis * std::sin(angle * 0.5);
    return quat_matrix({v.x, v.y, v.z, std::cos(angle * 0.5)});
}
// the direction at a right angle to a that Maya takes when any would do
inline V3 across(V3 a) {
    const double x = std::abs(a.x), y = std::abs(a.y), z = std::abs(a.z);
    return norm(x > y && x > z ? V3{-a.y, a.x, 0.0} : y > z ? V3{0.0, -a.z, a.y} : V3{a.z, 0.0, -a.x});
}
inline M4 shortest_arc(V3 a, V3 b) {
    const double d = dot(a, b);
    const V3 c = cross(a, b);
    if (d < 0.0 && length(c) < 1e-5) return axis_angle(across(a), kPi);
    return quat_matrix({c.x, c.y, c.z, 1.0 + d});
}

// NURBS ---------------------------------------------------------------------------
constexpr int kMaxDegree = 7;
struct Basis {
    int first = 0;
    double n[kMaxDegree + 1], d[kMaxDegree + 1];
};
inline Basis basis(const double* knots, int degree, int count, double u) {
    const int last = count - 1;
    u = std::min(std::max(u, knots[degree]), knots[last + 1]);
    int span = degree;
    while (span < last && u >= knots[span + 1]) ++span;
    Basis b;
    double left[kMaxDegree + 1] = {}, right[kMaxDegree + 1] = {}, low[kMaxDegree + 1] = {};
    b.n[0] = 1.0;
    low[0] = 1.0;                       // values one degree below, for the derivatives
    for (int j = 1; j <= degree; ++j) {
        if (j == degree) std::copy(b.n, b.n + j, low);
        left[j] = u - knots[span + 1 - j], right[j] = knots[span + j] - u;
        double saved = 0.0;
        for (int r = 0; r < j; ++r) {
            const double d = right[r + 1] + left[j - r], temp = d ? b.n[r] / d : 0.0;
            b.n[r] = saved + right[r + 1] * temp;
            saved = left[j - r] * temp;
        }
        b.n[j] = saved;
    }
    for (int r = 0; r <= degree; ++r) {
        double p = 0.0, q = 0.0;
        if (r > 0) {
            const double d = knots[span + r] - knots[span + r - degree];
            p = d ? low[r - 1] / d : 0.0;
        }
        if (r < degree) {
            const double d = knots[span + r + 1] - knots[span + r + 1 - degree];
            q = d ? low[r] / d : 0.0;
        }
        b.d[r] = degree * (p - q);
    }
    b.first = span - degree;
    return b;
}

struct Curve {
    const double* points;
    int count;
    const double* knots;
    int degree;
    double start() const { return knots[degree]; }
    double end() const { return knots[count]; }
    V3 at(double u, V3* tangent = nullptr) const {
        const Basis b = basis(knots, degree, count, u);
        V3 p, t;
        for (int i = 0; i <= degree; ++i) {
            const V3 cv = v3(points + (b.first + i) * 3);
            p = p + cv * b.n[i], t = t + cv * b.d[i];
        }
        if (tangent) *tangent = t;
        return p;
    }
    double speed(double u) const {
        V3 t;
        at(u, &t);
        return length(t);
    }
    double arc(double a, double b) const {
        static const double gauss[5][2] = {{-0.9061798459386640, 0.2369268850561891}, {-0.5384693101056831, 0.4786286704993665},
                                           {0.0, 0.5688888888888889}, {0.5384693101056831, 0.4786286704993665},
                                           {0.9061798459386640, 0.2369268850561891}};
        const double half = (b - a) * 0.5, mid = (a + b) * 0.5;
        double sum = 0.0;
        for (const auto& g : gauss) sum += g[1] * speed(mid + half * g[0]);
        return half * sum;
    }
};
// table: pairs (u, length from the start)
inline void arc_table(const Curve& c, double* table, int rows_count, int cuts = 4) {
    double previous = c.start(), total = 0.0;
    int n = 0;
    const auto put = [&](double u) {
        if (n < rows_count) table[n * 2] = u, table[n * 2 + 1] = total, ++n;
    };
    put(previous);
    for (int k = c.degree + 1; k <= c.count; ++k) {
        const double next = c.knots[k];
        if (next <= previous) continue;
        for (int i = 0; i < cuts; ++i) {
            const double a = previous + (next - previous) * i / cuts, b = previous + (next - previous) * (i + 1) / cuts;
            total += c.arc(a, b);
            put(b);
        }
        previous = next;
    }
}
inline double length_to_param(const Curve& c, const double* table, int count, double target) {
    if (target <= 0.0) return table[0];
    if (target >= table[count * 2 - 1]) return table[count * 2 - 2];
    int i = 0;
    while (i < count - 2 && target > table[(i + 1) * 2 + 1]) ++i;
    const double u0 = table[i * 2], l0 = table[i * 2 + 1], u1 = table[i * 2 + 2], l1 = table[i * 2 + 3];
    double u = u0 + (u1 - u0) * (target - l0) / (l1 - l0);
    for (int step = 0; step < 4; ++step) {
        const double speed = c.speed(u);
        if (speed < kEps) break;
        u = std::min(std::max(u - (l0 + c.arc(u0, u) - target) / speed, u0), u1);
    }
    return u;
}

inline double closest_param(const Curve& c, V3 p) {
    const auto miss = [&](double u) {
        const V3 d = c.at(u) - p;
        return dot(d, d);
    };
    constexpr int kCuts = 8;
    const auto cut = [&](int k, int i) { return c.knots[k] + (c.knots[k + 1] - c.knots[k]) * i / kCuts; };
    double best = c.start(), least = miss(best), low = best, high = best, previous = best;
    bool next = true;                   // the try after the best one is where the search ends
    const auto look = [&](double u) {
        if (next) high = u, next = false;
        const double d = miss(u);
        if (d < least) least = d, best = u, low = previous, high = u, next = true;
        previous = u;
    };
    for (int k = c.degree; k < c.count; ++k) {
        if (c.knots[k + 1] <= c.knots[k]) continue;
        for (int i = k == c.degree ? 1 : 0; i < kCuts; ++i)
            if (cut(k, i) > previous) look(cut(k, i));
    }
    look(c.end());
    for (int n = 0; n < 40; ++n) {
        const double a = low + (high - low) * 0.382, b = low + (high - low) * 0.618;
        (miss(a) < miss(b) ? high : low) = miss(a) < miss(b) ? b : a;
    }
    return (low + high) * 0.5;
}

struct Surface {
    const double* points;
    int du, dv, nu, nv;
    const double *ku, *kv;
    // Matrix at (u, v), both from 0 to 1 if unit: the normal and the U tangent on the chosen axes. world moves the points.
    M4 frame(double u, double v, bool unit, int normal_axis, int tangent_axis, const M4* world = nullptr) const {
        V3 at, tu, tv;
        if (unit) scale(u, v);
        look(u, v, at, tu, tv, world);
        V3 axes[3];
        const int a = normal_axis % 3, b = tangent_axis % 3, last = 3 - a - b;
        axes[a] = norm(cross(tu, tv)) * (normal_axis < 3 ? 1.0 : -1.0);
        axes[b] = norm(tu) * (tangent_axis < 3 ? 1.0 : -1.0);
        axes[last] = cross(axes[(last + 1) % 3], axes[(last + 2) % 3]);
        return rows(axes[0], axes[1], axes[2], at);
    }
    void scale(double& u, double& v) const { u = ku[du] + u * (ku[nu] - ku[du]), v = kv[dv] + v * (kv[nv] - kv[dv]); }
    // The point at (u, v) and the tangents along both.
    void look(double u, double v, V3& at, V3& tu, V3& tv, const M4* world = nullptr) const {
        const Basis bu = basis(ku, du, nu, u), bv = basis(kv, dv, nv, v);
        at = tu = tv = {};
        for (int i = 0; i <= du; ++i) {
            for (int j = 0; j <= dv; ++j) {
                V3 cv = v3(points + ((bu.first + i) * nv + bv.first + j) * 3);
                if (world) cv = point(cv, *world);
                at = at + cv * (bu.n[i] * bv.n[j]), tu = tu + cv * (bu.d[i] * bv.n[j]), tv = tv + cv * (bu.n[i] * bv.d[j]);
            }
        }
    }
};

struct Closest {                        // half the square of the distance, and how it changes along u and v
    double far = 0.0, change[2] = {0.0, 0.0};
};

// The same steps as closest_on_surface() in xmath.py, which says why.
inline void closest_on_surface(const Surface& surface, const bool (&closed)[2], V3 goal, double (&at)[2]) {
    constexpr int kCuts = 6;
    const auto look = [&](double u, double v) {
        V3 p, tu, tv;
        surface.look(u, v, p, tu, tv);
        const V3 away = p - goal;
        return Closest{0.5 * dot(away, away), {dot(away, tu), dot(away, tv)}};
    };
    const auto cuts_of = [&](const double* knots, int degree, int count) {
        std::vector<double> tries;
        for (int k = degree; k < count; ++k)
            if (knots[k + 1] > knots[k])
                for (int i = 0; i < kCuts; ++i) tries.push_back(knots[k] + (knots[k + 1] - knots[k]) * i / kCuts);
        tries.push_back(knots[count]);
        return tries;
    };
    const std::vector<double> tries[2] = {cuts_of(surface.ku, surface.du, surface.nu), cuts_of(surface.kv, surface.dv, surface.nv)};
    double low[2], high[2], cell[2];
    for (int n = 0; n < 2; ++n) {
        low[n] = tries[n].front(), high[n] = tries[n].back();
        cell[n] = (high[n] - low[n]) / double(std::max<size_t>(tries[n].size() - 1, 1));
    }
    const auto inside = [&](double value, int n) {
        if (!closed[n]) return std::min(std::max(value, low[n]), high[n]);
        const double width = high[n] - low[n], rest = std::fmod(value - low[n], width);
        return low[n] + (rest < 0.0 ? rest + width : rest);
    };
    Closest best;
    bool first = true;
    for (const double u : tries[0]) {
        for (const double v : tries[1]) {
            const Closest found = look(u, v);
            if (first || found.far < best.far) best = found, at[0] = u, at[1] = v, first = false;
        }
    }
    for (int turn = 0; turn < 20; ++turn) {
        bool free[2];
        double bend[2][2];
        for (int n = 0; n < 2; ++n) {
            free[n] = closed[n] || !((at[n] <= low[n] && best.change[n] > 0.0) || (at[n] >= high[n] && best.change[n] < 0.0));
            const double step = cell[n] * 1e-4 * (at[n] + cell[n] * 1e-4 > high[n] ? -1.0 : 1.0);
            const Closest near_by = n == 0 ? look(at[0] + step, at[1]) : look(at[0], at[1] + step);
            for (int k = 0; k < 2; ++k) bend[n][k] = (near_by.change[k] - best.change[k]) / step;
        }
        const double a = bend[0][0], b = 0.5 * (bend[0][1] + bend[1][0]), c = bend[1][1], size = a * c - b * b;
        double move[2];
        if (free[0] && free[1] && a > 0.0 && size > 1e-12 * a * std::abs(c)) {
            move[0] = (b * best.change[1] - c * best.change[0]) / size;
            move[1] = (b * best.change[0] - a * best.change[1]) / size;
        } else {
            move[0] = free[0] && a > 0.0 ? -best.change[0] / a : 0.0;
            move[1] = free[1] && c > 0.0 ? -best.change[1] / c : 0.0;
        }
        double part = 1.0, to[2] = {at[0], at[1]};
        Closest found;
        bool better = false;
        for (int half = 0; half < 8 && !better; ++half) {
            if (half) part *= 0.5;
            for (int n = 0; n < 2; ++n) to[n] = inside(at[n] + move[n] * part, n);
            found = look(to[0], to[1]);
            better = found.far < best.far;
        }
        if (!better) break;
        best = found, at[0] = to[0], at[1] = to[1];
        if (std::max(std::abs(move[0]) / cell[0], std::abs(move[1]) / cell[1]) * part < 1e-9) break;
    }
    static const int kWays[8][2] = {{1, 0}, {-1, 0}, {0, 1}, {0, -1}, {1, 1}, {-1, -1}, {1, -1}, {-1, 1}};
    for (double step = 0.25; step > 1e-9;) {
        bool better = false;
        for (const auto& way : kWays) {
            const double to[2] = {inside(at[0] + way[0] * step * cell[0], 0), inside(at[1] + way[1] * step * cell[1], 1)};
            const Closest found = look(to[0], to[1]);
            if (found.far < best.far * (1.0 - 1e-15)) best = found, at[0] = to[0], at[1] = to[1], better = true;
        }
        if (!better) step *= 0.25;
    }
}

// inverse kinematics ----------------------------------------------------------------
struct Joint {                          // the 18 inputs listed in ik._JOINT
    V3 translate, scale, orient, inverse_scale, rest;
    int order = 0;
    bool compensate = false;
    M4 offset;
};
constexpr int kJointInputs = 18;
inline Joint read_joint(const double* const* in) {
    const auto v = [in](int i) { return V3{*in[i], *in[i + 1], *in[i + 2]}; };
    Joint j;
    j.translate = v(0), j.scale = v(3), j.order = int(*in[6]), j.orient = v(7), j.compensate = *in[10] != 0.0;
    j.inverse_scale = v(11), j.rest = v(14), j.offset = m4(in[17]);
    return j;
}
inline double inverse_or_one(double v) { return v ? 1.0 / v : 1.0; }

// matrix of everything after the rotation
inline M4 joint_after(const Joint& j) {
    M4 after = euler_matrix(j.orient);
    if (j.compensate) {
        const double s[3] = {inverse_or_one(j.inverse_scale.x), inverse_or_one(j.inverse_scale.y), inverse_or_one(j.inverse_scale.z)};
        for (int r = 0; r < 3; ++r)
            for (int c = 0; c < 3; ++c) after[r * 4 + c] *= s[c];
    }
    after[12] = j.translate.x, after[13] = j.translate.y, after[14] = j.translate.z;
    return mmul(after, j.offset);
}
inline M4 joint_local(const Joint& j, const M4& rotation) {
    return mmul(scaled_rows(rotation, j.scale, {}), joint_after(j));
}
// Where the root joint of a chain turns, right under its jointOrient. Maya solves there: no scale above the chain bends
// or shears it, so it reaches its handle also under a control scaled along one axis. The joint loses what is in the matrix.
inline M4 own_space(Joint& joint, const M4& parent) {
    Joint plain = joint;
    plain.orient = {};
    const M4 space = mmul(joint_after(plain), parent);
    joint.translate = {}, joint.compensate = false, joint.offset = M4();
    return space;
}
inline V3 to_rotate(const M4& world_rotation, const M4& after_world, int order) {
    return matrix_euler(ortho(mmul(world_rotation, minv(ortho(after_world)))), order);
}
inline void euler_axes(const Joint& j, V3 rotate, M4 space, V3 axes[3]) {
    const double r[3] = {rotate.x, rotate.y, rotate.z};
    for (int n = 2; n >= 0; --n) {
        const int i = kOrders[j.order][n];
        axes[i] = space.row(i);
        space = mmul(axis_turn(i, r[i]), space);
    }
}
inline V3 straight_rotate(const Joint& j, V3 rotate, V3 first, const M4& parent, V3 bone, const M4& space) {
    const V3 ahead = norm(first);
    for (int step = 0; step < 8; ++step) {
        const V3 b = norm(vector(bone, mmul(joint_local(j, euler_matrix(rotate, j.order)), parent)));
        V3 turn = cross(b, ahead);
        const double size = length(turn);
        if (size < 1e-9) break;
        turn = turn * (std::atan2(size, dot(b, ahead)) / size);
        const V3 u = norm(turn), v = cross(b, u);
        V3 axes[3];
        euler_axes(j, rotate, space, axes);
        const V3 p = {dot(axes[0], u), dot(axes[1], u), dot(axes[2], u)};
        const V3 q = {dot(axes[0], v), dot(axes[1], v), dot(axes[2], v)};
        const double pp = dot(p, p), pq = dot(p, q), qq = dot(q, q), det = pp * qq - pq * pq;
        if (det < 1e-12) break;
        rotate = rotate + (p * qq - q * pq) * (dot(turn, u) / det);
    }
    return rotate;
}
// Rotate of the middle joint that puts the end of the chain this far from its start. Like Maya: to bend less than the rest
// pose the three rotate values go together to the straight pose. To bend more they go down the steepest way, and where that
// cannot fold the chain any further they turn (conjugate gradients).
struct Bend {
    const Joint& joint;
    V3 first;
    const M4& parent;
    V3 bone;
    M4 after;
    struct Place {
        double size, slope;                 // squared length of the chain, and how it changes on the way
        V3 rotate;
    };
    double at(V3 rotate, V3& slopes) const {
        const V3 turned = vector(bone, euler_matrix(rotate, joint.order));
        const V3 whole = first + vector(vector(turned, after), parent);
        V3 axes[3];
        euler_axes(joint, rotate, M4(), axes);
        const auto slope = [&](V3 axis) { return 2.0 * dot(whole, vector(vector(cross(axis, turned), after), parent)); };
        slopes = {slope(axes[0]), slope(axes[1]), slope(axes[2])};
        return dot(whole, whole);
    }
    Place along(V3 start, V3 way, double t) const {
        V3 slopes;
        const V3 rotate = start + way * t;
        const double size = at(rotate, slopes);
        return {size, dot(slopes, way), rotate};
    }
    // Between two places: where the chain has the wanted squared length, or where it is shortest.
    double settle(V3 start, V3 way, double low, double high, const double* wanted) const {
        const bool rising = !wanted || along(start, way, high).size > *wanted;
        double t = (low + high) * 0.5;
        for (int n = 0; n < 60; ++n) {
            const Place here = along(start, way, t);
            const double over = wanted ? here.size - *wanted : here.slope;
            ((over > 0.0) == rising ? high : low) = t;
            const double last = t;
            t = (low + high) * 0.5;
            if (wanted && here.slope) {     // Newton while it stays between them
                const double next = last - over / here.slope;
                if (low < next && next < high) t = next;
            }
            if (std::abs(t - last) < 1e-12) break;
        }
        return t;
    }
};
inline V3 bend_joint(const Joint& j, V3 first, const M4& parent, V3 effector, V3 normal, double reach) {
    const V3 bone = {effector.x * j.scale.x, effector.y * j.scale.y, effector.z * j.scale.z};
    const Bend bend = {j, first, parent, bone, joint_after(j)};
    const double goal = reach * reach;
    V3 slopes, rotate = j.rest;
    double size = bend.at(rotate, slopes);
    const double tiny = 1e-7 * size;
    if (std::abs(size - goal) < 1e-12 * size) return rotate;
    const M4 after = mmul(bend.after, parent);
    M4 space = ortho(after);
    if (mirrored(after)) space = negate_axes(space);
    const bool flat = length(slopes) <= tiny;
    const auto together = [&](V3 end) {     // the three values go in a line to this pose
        const V3 way = end - j.rest;
        if ((bend.along(j.rest, way, 1.0).size - goal) * (goal - size) <= 0.0) return end;      // out of reach
        return j.rest + way * bend.settle(j.rest, way, 0.0, 1.0, &goal);
    };
    if (goal > size) return flat ? rotate : together(straight_rotate(j, rotate, first, parent, effector, space));
    V3 down = slopes * -1.0, way = down;
    if (!flat) {                            // when the steepest way all but ends with one bone on the other: to that pose
        const V3 unit = norm(down);
        double t = 0.0;
        while (t < 8.0 && bend.along(rotate, unit, t + 0.2).slope < 0.0) t += 0.2;
        const Bend::Place bent = bend.along(rotate, unit, bend.settle(rotate, unit, t, t + 0.2, nullptr));
        const double a = length(first), b = length(vector(bone, after));
        if (bent.size - (a - b) * (a - b) < 1e-5 * (a + b) * (a + b)) {     // the tolerance of ikRPsolver
            return together(straight_rotate(j, bent.rotate, first * -1.0, parent, effector, space));
        }
    }
    if (flat) {                             // straight: around the pole
        V3 axes[3];
        euler_axes(j, rotate, space, axes);
        way = {dot(normal, axes[0]), dot(normal, axes[1]), dot(normal, axes[2])};
    }
    for (int turns = 0; turns < 8 && length(way) > tiny; ++turns) {
        const V3 unit = way * (1.0 / length(way));
        double t = 0.0;
        Bend::Place place = {};
        while (t < 8.0) {                   // the first place short enough, or where it gets longer again
            place = bend.along(rotate, unit, t + 0.2);
            if (place.size <= goal || place.slope >= 0.0) break;
            t += 0.2;
        }
        double end = t + 0.2;
        if (place.size > goal) {
            end = bend.settle(rotate, unit, t, end, nullptr);
            place = bend.along(rotate, unit, end);
        }
        if (place.size <= goal) return rotate + unit * bend.settle(rotate, unit, t, end, &goal);
        rotate = place.rotate;
        const V3 before = down;
        bend.at(rotate, slopes);
        down = slopes * -1.0;
        const double square = dot(before, before);
        way = down + way * (square > tiny * tiny ? dot(down, down - before) / square : 0.0);
    }
    return rotate;
}
// The solvers work in own_space. The callers bring handle, pole, curve and up vectors into it.
inline void solve_rp(V3 handle, V3 pole, double twist, V3 effector, const Joint* joints, V3* rotates) {
    const Joint &first = joints[0], &second = joints[1];
    const M4 after1 = joint_after(first);
    const M4 w1 = joint_local(first, euler_matrix(first.rest, first.order));
    M4 w2 = mmul(joint_local(second, euler_matrix(second.rest, second.order)), w1);
    const V3 s = translation(w1), m = translation(w2), e = point(effector, w2);
    const V3 a = m - s, b = e - m, goal = handle - s;
    V3 normal = cross(a, b);
    if (length(normal) < 1e-7 * length(a) * length(b)) normal = cross(pole, a);
    normal = norm(normal, {0.0, 0.0, 1.0});
    rotates[1] = bend_joint(second, a, w1, effector, normal, length(goal));
    w2 = mmul(joint_local(second, euler_matrix(rotates[1], second.order)), w1);
    const V3 axis0 = norm(point(effector, w2) - s), side0 = norm(cross(axis0, normal));
    const V3 axis1 = norm(goal, axis0);
    V3 side1 = norm(perp(pole, axis1));
    if (length(side1) < 0.5) side1 = norm(vector(side0, shortest_arc(axis0, axis1)));
    M4 r1 = mmul(minv(rows(axis0, side0, cross(axis0, side0))), rows(axis1, side1, cross(axis1, side1)));
    if (twist) r1 = mmul(r1, axis_angle(axis1, twist));
    rotates[0] = to_rotate(mmul(ortho(w1), r1), after1, first.order);
}
inline void solve_sc(const M4& handle, V3 effector, V3 scale, const Joint& joint, V3* rotates) {
    // in a stretched space Maya takes the matrix for a rotation as it is, see solve_sc() in ik.py
    const M4 after = joint_after(joint), world = mmul(quat_matrix(matrix_quat(mmul(handle, minv(after)))), after);
    const V3 bone = norm(vector({effector.x * scale.x, effector.y * scale.y, effector.z * scale.z}, world), {1.0, 0.0, 0.0});
    const V3 goal = norm(translation(handle) - translation(after), bone);
    rotates[0] = to_rotate(mmul(world, shortest_arc(bone, goal)), after, joint.order);
}
inline bool point_at_distance(const Curve& c, V3 center, double distance, double start, double& found) {
    const auto far_enough = [&](double u) { return length(c.at(u) - center) >= distance; };
    double low = start;
    for (int i = 1; i <= 16; ++i) {
        double high = start + (c.end() - start) * i / 16;
        if (far_enough(high)) {
            for (int n = 0; n < 40; ++n) {
                const double mid = (low + high) * 0.5;
                (far_enough(mid) ? high : low) = mid;
            }
            found = (low + high) * 0.5;
            return true;
        }
        low = high;
    }
    return false;
}
inline V3 root_on_curve(const double* points, const M4& parent, const M4& offset) {
    return point(v3(points), minv(mmul(offset, parent)));
}
inline void solve_spline(const Curve& curve, const M4& inside, V3 effector, V3 up0, V3 up1, V3 up_axis, double roll,
                         double twist, std::vector<Joint>& joints, V3* rotates) {
    const int last = int(joints.size()) - 1;
    up0 = norm(up0), up1 = norm(up1);
    const double between = std::atan2(length(cross(up0, up1)), dot(up0, up1));
    double u = curve.start();
    M4 parent;
    for (int n = 0; n <= last; ++n) {
        const Joint& joint = joints[n];
        const M4 after = mmul(joint_after(joint), parent);
        const V3 here = translation(after), offset = n == last ? effector : joints[n + 1].translate;
        const double size = length(vector(offset * joint.scale.x, after));
        V3 ahead;
        double found = 0.0;
        if (point_at_distance(curve, here, size, u, found)) {
            u = found;
            ahead = norm(curve.at(u) - here);
        } else {
            V3 tangent;
            const V3 to_end = curve.at(curve.end(), &tangent) - here;
            ahead = length(to_end) > 1e-4 ? norm(to_end) : norm(tangent);
        }
        const double t = last ? double(n) / last : 0.0;
        const bool same = std::sin(between) < 1e-6;
        const V3 mixed = up0 * (same ? 1.0 - t : std::sin(between * (1.0 - t))) + up1 * (same ? t : std::sin(between * t));
        V3 up = norm(perp(vector(mixed, inside), ahead));
        up = vector(up, axis_angle(ahead, roll + twist * t));
        const V3 forward = norm(offset, {1.0, 0.0, 0.0}), side = cross(ahead, up);
        const M4 local = rows(forward, up_axis, cross(forward, up_axis));
        const M4 world = mmul(minv(local), rows(ahead, up, mirrored(after) ? side * -1.0 : side));
        rotates[n] = to_rotate(world, after, joint.order);
        parent = mmul(joint_local(joint, euler_matrix(rotates[n], joint.order)), parent);
    }
}

// constraints -------------------------------------------------------------------------
struct Followed {                       // a target that has weight: its rotate and rotate order
    V3 rotate;
    double order;
};
struct QuatBlend {                      // the two interpType of Maya, see blend_quats() in nodes.py
    bool average;
    double total;                       // of all the weights
    bool empty = true;
    Q4 value{0.0, 0.0, 0.0, 0.0};
    void add(Q4 q, double w) {
        if (average) value = {value.x + q.x * w, value.y + q.y * w, value.z + q.z * w, value.w + q.w * w};
        else value = empty ? q : slerp(value, q, w / total);
        empty = false;
    }
};
inline Q4 target_quat(Q4 turn, const M4& parent, const M4& parent_inverse) {
    return quat_mul(turn, euler_quat(matrix_euler(constraint_rotation(mmul(parent, parent_inverse)))));
}
inline V3 joint_euler(M4 local, V3 orient, double order, int followed_count, const Followed& followed, V3 offset = {}) {
    if (orient.x || orient.y || orient.z) local = mmul(local, minv(euler_matrix(orient)));
    const V3 angles = followed_count == 1 && followed.order == order ? closest_euler(local, followed.rotate, int(order))
                                                                     : matrix_euler(local, int(order));
    if (!offset.x && !offset.y && !offset.z) return angles;
    return closest_euler(mmul(euler_matrix(offset, int(order)), local), angles + offset, int(order));
}
inline M4 joint_matrix(V3 t, V3 r, V3 s, int order, V3 orient, bool compensate, V3 inverse) {
    M4 m = euler_matrix(r, order);
    if (orient.x || orient.y || orient.z) m = mmul(m, euler_matrix(orient));
    const double row[3] = {s.x, s.y, s.z};
    const double column[3] = {compensate ? inverse_or_one(inverse.x) : 1.0, compensate ? inverse_or_one(inverse.y) : 1.0,
                              compensate ? inverse_or_one(inverse.z) : 1.0};
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) m[i * 4 + j] *= row[i] * column[j];
    m[12] = t.x, m[13] = t.y, m[14] = t.z;
    return m;
}

// program ------------------------------------------------------------------------------
// X(name): the order here is the operation code, the same list is in program.py
#define MRIG_OPS(X)                                                                                                  \
    X(same) X(simple_matrix) X(joint_matrix) X(full_matrix) X(mmul) X(minv) X(both) X(locator) X(multiply) X(divide) \
    X(power) X(add_all) X(subtract_all) X(average) X(blend_colors) X(clamp) X(condition) X(reverse) X(blend_two)     \
    X(weighted_sum) X(anim_blend) X(angle_between) X(axis_angle_quat) X(vector_product) X(distance_between)          \
    X(distance_points) X(quat_compose) X(translation) X(split) X(matrix_euler) X(matrix_quat) X(quat_euler)          \
    X(euler_quat) X(mult_all) X(weighted_matrix) X(pick_matrix) X(blend_matrix) X(aim_matrix) X(parent_constraint)   \
    X(orient_constraint) X(point_constraint) X(pole_vector) X(scale_constraint) X(drive_points) X(world_points)      \
    X(skin) X(blend_shape) X(surface_frame) X(arc_table) X(arc_length) X(motion_path) X(root_on_curve) X(ik_rp)      \
    X(ik_sc) X(ik_spline) X(remap) X(pair_blend) X(aim_constraint) X(wire_places) X(wire) X(follicle) X(curve_at)     \
    X(curve_cv) X(axis_angle_euler) X(set_range) X(sine) X(driven_key) X(matrix_of) X(or_rest) X(limited)          \
    X(surface_point) X(closest_on_surface) X(combine)

enum class Code : int32_t {
#define X(name) name,
    MRIG_OPS(X)
#undef X
        count
};

class Program {
public:
    struct Plug {
        std::string name;               // "node.attr"
        int32_t slot = 0;
    };
    std::vector<Plug> inputs, outputs;

    // Little-endian: "MRIG" version, then counted arrays (see program.py).
    bool load(const uint8_t* data, size_t size) {
        Reader r{data, data + size};
        if (size < 8 || std::memcmp(data, "MRIG", 4) != 0) return fail("not a compiled rig");
        r.at += 4;
        if (r.i32() != 2) return fail("compiled rig of another version");
        if (r.i32() != int32_t(Code::count)) return fail("compiled rig with other operations");
        read(r, offsets_);              // slot -> first double, plus one past the end
        read(r, values_);
        read(r, params_);
        read(r, slots_);
        std::vector<int32_t> flat;      // per op: code, params first, params count, ins first, ins count, outs first, outs count
        read(r, flat);
        inputs.clear(), outputs.clear();
        read(r, inputs);
        read(r, outputs);
        read(r, limits_);
        if (r.broken || limits_.size() != inputs.size() * 2 || offsets_.empty() || flat.size() % 7) return fail("damaged compiled rig");
        const int32_t slot_count = int32_t(offsets_.size()) - 1;
        ops_.clear();
        for (size_t i = 0; i < flat.size(); i += 7) {
            const int32_t* f = &flat[i];
            const Op op = {f[0], f[1], f[2], f[3], f[4], f[5], f[6]};
            const auto inside = [](int32_t first, int32_t count, size_t total) {
                return first >= 0 && count >= 0 && size_t(first) + size_t(count) <= total;
            };
            if (op.code < 0 || op.code >= int32_t(Code::count) || !inside(op.param, op.param_count, params_.size())
                || !inside(op.in, op.in_count, slots_.size()) || !inside(op.out, op.out_count, slots_.size())) {
                return fail("damaged compiled rig");
            }
            ops_.push_back(op);
        }
        for (const int32_t s : slots_)
            if (s < 0 || s >= slot_count) return fail("damaged compiled rig");
        for (const auto* plugs : {&inputs, &outputs})
            for (const Plug& p : *plugs)
                if (p.slot < 0 || p.slot >= slot_count) return fail("damaged compiled rig");
        for (size_t i = 0; i + 1 < offsets_.size(); ++i)
            if (offsets_[i] < 0 || offsets_[i + 1] < offsets_[i] || size_t(offsets_[i + 1]) > values_.size())
                return fail("damaged compiled rig");
        changed_.assign(slot_count, 0);
        pending_ = false;
        defaults_.clear();
        for (const Plug& p : inputs) defaults_.push_back(values_[offsets_[p.slot]]);
        return true;
    }

    const std::string& error() const { return error_; }
    double default_of(int input) const { return defaults_[input]; }
    double input(int index) const { return values_[offsets_[inputs[index].slot]]; }
    void set(int index, double value) {
        const int32_t slot = inputs[index].slot;
        value = std::min(std::max(value, limits_[index * 2]), limits_[index * 2 + 1]);
        double& here = values_[offsets_[slot]];
        if (std::abs(here - value) > 1e-12) here = value, changed_[slot] = 1, pending_ = true;
    }
    const double* output(int index) const { return &values_[offsets_[outputs[index].slot]]; }
    int output_size(int index) const { return size_of(outputs[index].slot); }

    // Runs what the changed inputs reach, skipping whatever comes out the same. Returns the operations run.
    int evaluate() {
        if (!pending_) return 0;
        int ran = 0;
        for (const Op& op : ops_) {
            bool needed = false;
            for (int i = 0; i < op.in_count && !needed; ++i) needed = changed_[slots_[op.in + i]] != 0;
            if (!needed) continue;
            in_.resize(op.in_count);
            for (int i = 0; i < op.in_count; ++i) in_[i] = &values_[offsets_[slots_[op.in + i]]];
            int total = 0;
            for (int i = 0; i < op.out_count; ++i) total += size_of(slots_[op.out + i]);
            result_.assign(total, 0.0);
            run(op, in_.data(), result_.data());
            const double* from = result_.data();
            for (int i = 0; i < op.out_count; ++i) {
                const int32_t slot = slots_[op.out + i];
                const size_t bytes = size_of(slot) * sizeof(double);
                double* to = values_.data() + offsets_[slot];
                if (std::memcmp(to, from, bytes) != 0) std::memcpy(to, from, bytes), changed_[slot] = 1;
                from += size_of(slot);
            }
            ++ran;
        }
        std::fill(changed_.begin(), changed_.end(), uint8_t(0));
        pending_ = false;
        return ran;
    }

private:
    struct Op {
        int32_t code, param, param_count, in, in_count, out, out_count;
    };
    struct Reader {
        const uint8_t *at, *end;
        bool broken = false;
        bool take(void* to, size_t bytes) {
            if (broken || size_t(end - at) < bytes) return !(broken = true);
            if (bytes) std::memcpy(to, at, bytes);
            at += bytes;
            return true;
        }
        int32_t i32() {
            int32_t v = 0;
            take(&v, 4);
            return v;
        }
        size_t count(size_t each) {
            const int32_t n = i32();
            if (n < 0 || size_t(end - at) / each < size_t(n)) broken = true;
            return broken ? 0 : size_t(n);
        }
    };
    template <class T>
    static void read(Reader& r, std::vector<T>& out) {
        out.resize(r.count(sizeof(T)));
        r.take(out.data(), out.size() * sizeof(T));
    }
    static void read(Reader& r, std::vector<Plug>& out) {
        out.resize(r.count(8));
        for (Plug& p : out) {
            p.slot = r.i32();
            p.name.resize(r.count(1));
            r.take(&p.name[0], p.name.size());
        }
    }
    bool fail(const char* why) {
        error_ = why;
        ops_.clear(), inputs.clear(), outputs.clear();
        return false;
    }
    int size_of(int32_t slot) const { return offsets_[slot + 1] - offsets_[slot]; }

    static void put(double* out, V3 v) { out[0] = v.x, out[1] = v.y, out[2] = v.z; }
    static void put(double* out, const M4& m) { std::memcpy(out, m.m, sizeof(m.m)); }
    static void put(double* out, Q4 q) { out[0] = q.x, out[1] = q.y, out[2] = q.z, out[3] = q.w; }

    // ikBlend between the stored rotate and the solved one
    static void put_blend(double* out, double weight, const V3* solved, const double* const* rest, const Joint* joints, int count) {
        for (int i = 0; i < count; ++i) {
            V3 r = solved[i];
            if (weight < 1.0) {
                const V3 stored = {*rest[i * 3], *rest[i * 3 + 1], *rest[i * 3 + 2]};
                const int order = joints[i].order;
                r = matrix_euler(quat_matrix(slerp(matrix_quat(euler_matrix(stored, order)),
                                                   matrix_quat(euler_matrix(r, order)), weight)), order);
            }
            put(out + i * 3, r);
        }
    }
    // see _aim in nodes.py
    static M4 aim_turn(V3 own_aim, V3 own_up, V3 aim, V3 up) {
        own_aim = norm(own_aim), aim = norm(aim);
        const M4 turn = shortest_arc(own_aim, aim);
        V3 own_side = perp(vector(norm(own_up), turn), aim), side = perp(up, aim), axis = aim;
        const double size = length(own_side) * length(side);
        if (size < 1e-5) return turn;
        own_side = norm(own_side), side = norm(side);
        const double same = dot(own_side, side);
        double apart = dot(cross(own_side, side), aim);
        if (std::abs(apart) * size < 1e-5) {
            if (same > 0.0) return turn;
            if (std::abs(apart) >= 2e-5) axis = across(own_side), apart = std::abs(apart);
        }
        return mmul(turn, axis_angle(axis, std::atan2(apart, same)));
    }
    static V3 average_point(const double* const* in, int count) {
        double total = 0.0;
        V3 position;
        for (int n = 0; n + 11 <= count; n += 11) {
            const double* const* t = in + n;
            const V3 local = {*t[0] + *t[3] + *t[6], *t[1] + *t[4] + *t[7], *t[2] + *t[5] + *t[8]};
            position = position + point(local, m4(t[9])) * *t[10];
            total += *t[10];
        }
        return total ? position * (1.0 / total) : position;
    }

    void run(const Op& op, const double* const* in, double* out) const {
        const double* p = params_.data() + op.param;
        const int n = op.in_count;
        const auto s = [in](int i) { return *in[i]; };
        const auto v = [in](int i) { return V3{*in[i], *in[i + 1], *in[i + 2]}; };
        const auto m = [in](int i) { return m4(in[i]); };
        const auto points_in = [&](int i) { return size_of(slots_[op.in + i]) / 3; };
        switch (Code(op.code)) {
        case Code::same: std::memcpy(out, in[0], size_of(slots_[op.out]) * sizeof(double)); break;
        case Code::simple_matrix: put(out, scaled_rows(euler_matrix(v(3), int(s(9))), v(6), v(0))); break;
        case Code::joint_matrix: put(out, joint_matrix(v(0), v(3), v(6), int(s(9)), v(10), s(13) != 0.0, v(14))); break;
        case Code::full_matrix: {
            const V3 t = v(0), r = v(3), sc = v(6), h = v(10), rp = v(13), rt = v(16), sp = v(19), st = v(22), ax = v(25);
            const M4 scale = rows({sc.x, 0.0, 0.0}, {h.x * sc.y, sc.y, 0.0}, {h.y * sc.z, h.z * sc.z, sc.z});
            M4 a = mmul(rows({1, 0, 0}, {0, 1, 0}, {0, 0, 1}, sp * -1.0), scale);
            const V3 moved = a.row(3) + sp + st - rp;
            a[12] = moved.x, a[13] = moved.y, a[14] = moved.z;
            a = mmul(mmul(a, euler_matrix(ax)), euler_matrix(r, int(s(9))));
            put(out, rows(a.row(0), a.row(1), a.row(2), a.row(3) + rp + rt + t));
            break;
        }
        case Code::mmul: put(out, mmul(m(0), m(1))); break;
        case Code::minv: put(out, minv(m(0))); break;
        case Code::both: *out = std::abs(s(0)) >= 0.5 && std::abs(s(1)) >= 0.5 ? 1.0 : 0.0; break;     // Maya rounds
        case Code::locator: put(out, point(v(0), m(3))); break;
        case Code::multiply: *out = s(0) * s(1); break;
        case Code::divide: *out = s(1) ? s(0) / s(1) : 0.0; break;
        case Code::power: {
            const double r = std::pow(s(0), s(1));
            *out = std::isfinite(r) ? r : 0.0;
            break;
        }
        case Code::add_all:
            for (int i = 0; i < n; ++i) *out += s(i);
            break;
        case Code::subtract_all:
            *out = s(0);
            for (int i = 1; i < n; ++i) *out -= s(i);
            break;
        case Code::average:
            for (int i = 0; i < n; ++i) *out += s(i) / n;
            break;
        case Code::blend_colors: *out = s(1) * s(0) + s(2) * (1.0 - s(0)); break;
        case Code::clamp: *out = s(0) < s(1) ? s(1) : (s(0) > s(2) ? s(2) : s(0)); break;
        case Code::condition: {
            const double a = s(0), b = s(1);
            const bool near_equal = std::abs(a - b) < 1e-6;
            const bool tests[6] = {near_equal, !near_equal, a > b, a >= b, a < b, a <= b};
            *out = tests[int(p[0])] ? s(2) : s(3);
            break;
        }
        case Code::reverse: *out = 1.0 - s(0); break;
        case Code::blend_two: *out = s(1) * (1.0 - s(0)) + s(2) * s(0); break;
        case Code::weighted_sum:
            for (int i = 0; i < n / 2; ++i) *out += s(i) * s(i + n / 2);
            break;
        case Code::anim_blend: *out = s(0) * s(2) + s(1) * s(3); break;
        case Code::angle_between: {
            const V3 a = v(0);
            V3 axis = cross(a, v(3));
            const double size = length(axis), along = dot(a, v(3));
            if (size <= 1e-9 * std::abs(along)) {       // on one line: Z, or what Maya takes to turn around
                const double x = std::abs(a.x), y = std::abs(a.y), z = std::abs(a.z);
                if (along >= 0.0) axis = {0.0, 0.0, 1.0};
                else if (x >= y && x >= z) axis = {-a.y, a.x, 0.0};
                else if (y >= z) axis = {0.0, -a.z, a.y};
                else axis = {a.z, 0.0, -a.x};
            }
            *out = std::atan2(size, along), put(out + 1, norm(axis, {0.0, 0.0, 1.0}));
            break;
        }
        case Code::axis_angle_quat: {
            const V3 axis = norm(v(1)) * std::sin(s(0) * 0.5);
            put(out, Q4{axis.x, axis.y, axis.z, std::cos(s(0) * 0.5)});
            break;
        }
        case Code::vector_product: {
            const int operation = int(p[0]);
            const bool unit = p[1] != 0.0;
            V3 a = v(1), b = v(4);
            if (operation == 1) {
                if (unit) a = norm(a), b = norm(b);
                out[0] = out[1] = out[2] = dot(a, b);
                break;
            }
            const V3 r = operation == 2 ? cross(a, b) : operation == 3 ? vector(a, m(0)) : operation == 4 ? point(a, m(0)) : a;
            put(out, unit ? norm(r) : r);
            break;
        }
        case Code::distance_between: *out = length(point(v(2), m(0)) - point(v(5), m(1))); break;
        case Code::distance_points: *out = length(v(0) - v(3)); break;
        case Code::quat_compose: put(out, scaled_rows(quat_matrix({s(3), s(4), s(5), s(6)}), v(7), v(0))); break;
        case Code::translation: put(out, m(0).row(3)); break;
        case Code::split: {
            const Parts d = decompose(m(0));
            put(out, d.scale);
            put(out + 3, d.rot);
            break;
        }
        case Code::matrix_euler: put(out, matrix_euler(m(0), int(s(1)))); break;
        case Code::matrix_quat: put(out, matrix_quat(m(0))); break;
        case Code::quat_euler: put(out, matrix_euler(quat_matrix({s(0), s(1), s(2), s(3)}), int(s(4)))); break;
        case Code::euler_quat: put(out, matrix_quat(euler_matrix(v(0), int(s(3))))); break;
        case Code::mult_all: {
            M4 r = m(0);
            for (int i = 1; i < n; ++i) r = mmul(r, m(i));
            put(out, r);
            break;
        }
        case Code::weighted_matrix:
            for (int i = 0; i < n / 2; ++i)
                for (int e = 0; e < 16; ++e) out[e] += in[i][e] * s(n / 2 + i);
            break;
        case Code::pick_matrix: {
            const Parts d = decompose(m(0));
            put(out, compose(p[2] ? d.scale : V3{1, 1, 1}, p[1] ? d.rot : M4{}, p[3] ? d.shear : V3{}, p[0] ? d.trans : V3{}));
            break;
        }
        case Code::blend_matrix: {
            M4 r = m(0);
            for (int i = 2; i + 6 <= n; i += 6) {
                const double w = s(i + 1) * s(1);
                if (!w) continue;
                const Parts a = decompose(r), b = decompose(m(i));
                const M4 rot = quat_matrix(slerp(matrix_quat(a.rot), matrix_quat(b.rot), w * s(i + 3)));
                r = compose(lerp(a.scale, b.scale, w * s(i + 4)), rot, lerp(a.shear, b.shear, w * s(i + 5)),
                            lerp(a.trans, b.trans, w * s(i + 2)));
            }
            put(out, r);
            break;
        }
        case Code::aim_matrix: {
            const int primary = int(p[0]), secondary = int(p[1]);
            const M4 inside = minv(m(0));       // it turns before the scale and shear of the input, not after
            const auto goal = [&](int mode, V3 target, const M4& space) {
                return norm(mode == 1 ? point(point(target, space), inside) : vector(vector(target, space), inside));
            };
            const V3 want = primary ? goal(primary, v(6), m(1)) : V3{};
            M4 rot;
            if (length(want) >= 0.5) {
                rot = shortest_arc(norm(v(3)), want);
                if (secondary) {
                    const V3 up = perp(vector(v(9), rot), want), aim = perp(goal(secondary, v(12), m(2)), want);
                    if (length(aim) > 1e-9 && length(up) > 1e-9)
                        rot = mmul(rot, axis_angle(want, std::atan2(dot(cross(up, aim), want), dot(up, aim))));
                }
            }
            if (s(15) != 1.0) rot = quat_matrix(slerp(Q4{0, 0, 0, 1}, matrix_quat(rot), s(15)));
            put(out, mmul(rot, m(0)));
            break;
        }
        case Code::parent_constraint: {
            const M4 pim = m(0);
            V3 position;
            double total = 0.0;
            for (int i = 17; i + 31 <= n; i += 31) total += std::max(s(i + 24), 0.0);
            QuatBlend blend{p[0] != 0.0, total};
            Followed followed{};
            int count = 0;
            for (int i = 17; i + 31 <= n; i += 31) {
                const double w = s(i + 24);
                if (w <= 0.0) continue;
                const V3 rotate = v(i + 3), orient = v(i + 10);
                const int order = int(s(i + 9));
                const M4 parent = m(i + 23);
                const M4 world = mmul(joint_matrix(v(i) + v(i + 17) + v(i + 20), rotate, v(i + 6), order, orient,
                                                   s(i + 13) != 0.0, v(i + 14)), parent);
                position = position + point(v(i + 25), world) * w;
                const Q4 own = quat_mul(euler_quat(rotate, order), euler_quat(orient));
                blend.add(target_quat(quat_mul(euler_quat(v(i + 28), int(s(1))), own), parent, pim), w);
                followed = {rotate, s(i + 9)};
                ++count;
            }
            if (!count) {
                put(out, v(11)), put(out + 3, v(14));
                break;
            }
            put(out, point(position * (1.0 / total), pim) - v(2) - v(5));
            put(out + 3, joint_euler(quat_matrix(blend.value), v(8), s(1), count, followed));
            break;
        }
        case Code::orient_constraint: {
            const M4 pim = m(0);
            double total = 0.0;
            for (int i = 8; i + 9 <= n; i += 9) total += std::max(s(i + 8), 0.0);
            QuatBlend blend{p[0] != 0.0, total};
            Followed followed{};
            int count = 0;
            for (int i = 8; i + 9 <= n; i += 9) {
                const double w = s(i + 8);
                if (w <= 0.0) continue;
                blend.add(target_quat(quat_mul(euler_quat(v(i), int(s(i + 3))), euler_quat(v(i + 4))), m(i + 7), pim), w);
                followed = {v(i), s(i + 3)};
                ++count;
            }
            put(out, joint_euler(quat_matrix(blend.value), v(2), s(1), count, followed, v(5)));
            break;
        }
        case Code::point_constraint: put(out, point(average_point(in + 10, n - 10), m(0)) - v(1) - v(4) + v(7)); break;
        case Code::pole_vector: put(out, vector(average_point(in + 8, n - 8) - point(v(2), m(1)), m(0)) + v(5)); break;
        case Code::scale_constraint: {
            // the weights are powers, and every target brings the offset and its sign, also without weight
            const auto part = [](double value, double weight) {
                return weight == 1.0 ? value : std::copysign(std::pow(std::abs(value), weight), value);
            };
            double total = 0.0;
            for (int i = 5; i + 5 <= n; i += 5) total += s(i + 4);
            if (!total) total = 1.0;
            V3 r = s(4) ? V3{1, 1, 1} : decompose(m(0)).scale;              // a joint that ignores the scale of its parent
            for (int i = 5; i + 5 <= n; i += 5) {
                const V3 q = decompose(m(i + 3)).scale;
                const double w = s(i + 4) / total, o = 1.0 / total;
                r = {r.x * part(s(i) * q.x, w) * part(s(1), o), r.y * part(s(i + 1) * q.y, w) * part(s(2), o),
                     r.z * part(s(i + 2) * q.z, w) * part(s(3), o)};
            }
            put(out, r);
            break;
        }
        case Code::drive_points: {      // params: n points, then (point, axis) of every input
            const int size = size_of(slots_[op.out]);
            std::memcpy(out, p, size * sizeof(double));
            for (int i = 0; i < n; ++i) out[int(p[size + i * 2]) * 3 + int(p[size + i * 2 + 1])] = s(i);
            break;
        }
        case Code::world_points: {
            const M4 world = m(1);
            for (int i = 0; i < points_in(0); ++i) put(out + i * 3, point(v3(in[0] + i * 3), world));
            break;
        }
        case Code::skin: {              // params: geomMatrix, then per point: count, (influence, weight)..
            const M4 geom = m4(p), back = minv(geom);
            const int count = (n - 1) / 2;
            std::vector<M4> bones(count);
            for (int i = 0; i < count; ++i) bones[i] = mmul(mmul(mmul(geom, m(1 + count + i)), m(1 + i)), back);
            p += 16;
            for (int i = 0; i < points_in(0); ++i) {
                V3 q;
                const int row = int(*p++);
                for (int k = 0; k < row; ++k, p += 2) q = q + point(v3(in[0] + i * 3), bones[int(p[0])]) * p[1];
                put(out + i * 3, q);
            }
            break;
        }
        case Code::blend_shape: {
            const int size = size_of(slots_[op.out]);
            std::memcpy(out, in[0], size * sizeof(double));
            for (int i = 1; i + 2 <= n; i += 2)
                for (int e = 0; e < size; ++e) out[e] += (in[i][e] - in[0][e]) * s(i + 1);
            break;
        }
        case Code::surface_frame: {     // params: degree u v, cvs u v, normal axis, tangent axis, normalized, knots u, knots v
            const int du = int(p[0]), dv = int(p[1]), nu = int(p[2]), nv = int(p[3]);
            const Surface surface = {in[0], du, dv, nu, nv, p + 7, p + 7 + nu + du + 1};
            put(out, surface.frame(s(1), s(2), p[6] != 0.0, int(p[4]), int(p[5])));
            break;
        }
        case Code::combine: {           // params: multiplied, the lowest, or their harmonic mean
            double lowest = s(0), product = 1.0, parts = 0.0;
            for (int i = 0; i < n; ++i) lowest = std::min(lowest, s(i)), product *= s(i), parts += 1.0 / s(i);
            *out = p[0] == 1.0 ? lowest : p[0] != 2.0 ? product : lowest > 0.0 ? n / parts : 0.0;
            break;
        }
        case Code::surface_point: {     // params: degree u v, cvs u v, fraction, knots u, knots v
            const int du = int(p[0]), dv = int(p[1]), nu = int(p[2]), nv = int(p[3]);
            const Surface surface = {in[0], du, dv, nu, nv, p + 5, p + 5 + nu + du + 1};
            double u = s(1), w = s(2);
            if (p[4]) surface.scale(u, w);
            V3 at, tu, tv;
            surface.look(u, w, at, tu, tv);
            const V3 normal = norm(cross(tu, tv));
            put(out, at), put(out + 3, normal), put(out + 6, normal), put(out + 9, norm(tu)), put(out + 12, norm(tv));
            put(out + 15, tu), put(out + 18, tv);
            break;
        }
        case Code::closest_on_surface: {        // params: degree u v, cvs u v, closed u v, knots u, knots v
            const int du = int(p[0]), dv = int(p[1]), nu = int(p[2]), nv = int(p[3]);
            const Surface surface = {in[0], du, dv, nu, nv, p + 6, p + 6 + nu + du + 1};
            const bool closed[2] = {p[4] != 0.0, p[5] != 0.0};
            double at[2];
            closest_on_surface(surface, closed, v(1), at);
            V3 place, tu, tv;
            surface.look(at[0], at[1], place, tu, tv);
            put(out, place), out[3] = at[0], out[4] = at[1];
            break;
        }
        case Code::follicle: {          // params: degree u v, cvs u v, knots u, knots v. A mirrored surface keeps its normal
            const int du = int(p[0]), dv = int(p[1]), nu = int(p[2]), nv = int(p[3]);
            const Surface surface = {in[0], du, dv, nu, nv, p + 4, p + 4 + nu + du + 1};
            const M4 world = m(1), frame = surface.frame(s(2), s(3), true, mirrored(world) ? 5 : 2, 0, &world);
            put(out, frame.row(3)), put(out + 3, matrix_euler(frame));
            break;
        }
        case Code::arc_table:           // params: degree, knots
            arc_table({in[0], points_in(0), p + 1, int(p[0])}, out, size_of(slots_[op.out]) / 2);
            break;
        case Code::arc_length: *out = in[0][size_of(slots_[op.in]) - 1]; break;
        case Code::motion_path: {       // params: fraction mode, degree, knots
            const Curve curve = {in[0], points_in(0), p + 2, int(p[1])};
            const int count = size_of(slots_[op.in + 1]) / 2;
            double u = s(2);
            if (p[0]) u = length_to_param(curve, in[1], count, std::clamp(u, 0.0, 1.0) * in[1][count * 2 - 1]);
            put(out, curve.at(u));
            break;
        }
        case Code::curve_at: {          // params: fraction mode, degree, knots
            const Curve curve = {in[0], points_in(0), p + 2, int(p[1])};
            put(out, curve.at(p[0] ? curve.start() + (curve.end() - curve.start()) * s(1) : s(1)));
            break;
        }
        case Code::curve_cv: put(out, v3(in[0] + int(p[0]) * 3)); break;
        case Code::wire_places: {       // params of both: degree, knots
            const Curve base = {in[2], points_in(2), p + 1, int(p[0])};
            const M4 space = m(1);
            for (int i = 0; i < points_in(0); ++i) out[i] = closest_param(base, point(v3(in[0] + i * 3), space));
            break;
        }
        case Code::wire: {              // every point stays next to its place on the base curve while that becomes the wire
            const Curve base = {in[2], points_in(2), p + 1, int(p[0])}, wire = {in[3], points_in(3), p + 1, int(p[0])};
            const M4 space = m(1), back = minv(space);
            const double envelope = s(5), dropoff = s(6), scale = s(7), rotation = s(8);
            for (int i = 0; i < points_in(0); ++i) {
                V3 from, to;
                const V3 start = base.at(in[4][i], &from), end = wire.at(in[4][i], &to);
                V3 away = point(v3(in[0] + i * 3), space) - start;
                double fade = dropoff ? 1.0 - dot(away, away) / (dropoff * dropoff) : 0.0;
                fade = std::max(fade, 0.0) * envelope;
                away = away * (1.0 + (scale - 1.0) * fade);
                from = norm(from), to = norm(to);
                const V3 axis = cross(from, to);
                const double size = length(axis);
                if (size > 1e-12)
                    away = vector(away, axis_angle(axis * (1.0 / size), std::atan2(size, dot(from, to)) * rotation * fade));
                put(out + i * 3, point(start + away + (end - start) * fade, back));
            }
            break;
        }
        case Code::remap: {             // params: (position, value, interpolation) of every key, in order
            const double low = s(1), high = s(2);
            const double at = high != low ? std::clamp((s(0) - low) / (high - low), 0.0, 1.0) : 0.0;
            const double* last = p + op.param_count - 3;
            double value = p[1];
            if (at > p[0]) {
                while (p < last && at >= p[3]) p += 3;
                value = p[1];
                if (p < last) {
                    const double part = (at - p[0]) / (p[3] - p[0]);
                    value += (p[4] - p[1]) * (p[2] == 0.0 ? 0.0 : p[2] == 1.0 ? part : 0.5 - 0.5 * std::cos(kPi * part));
                }
            }
            *out = s(3) + (s(4) - s(3)) * value;
            break;
        }
        case Code::set_range: {
            const double value = s(0), low = s(1), high = s(2), old_low = s(3), old_high = s(4);
            *out = old_low == old_high ? value
                 : low + (std::min(std::max(value, old_low), old_high) - old_low) / (old_high - old_low) * (high - low);
            break;
        }
        case Code::or_rest: {
            double total = 0.0;
            for (int i = 6; i < n; ++i) total += s(i);
            put(out, v(total > 0.0 ? 0 : 3));
            break;
        }
        case Code::limited: {           // a switch that is wired to a number gets it rounded
            double value = s(0);
            if (std::abs(s(1)) >= 0.5) value = std::max(value, s(2));
            if (std::abs(s(3)) >= 0.5) value = std::min(value, s(4));
            *out = value;
            break;
        }
        case Code::sine: *out = std::sin(s(0)); break;
        case Code::matrix_of: for (int i = 0; i < 16; ++i) out[i] = s(i); break;
        case Code::driven_key: {        // params: slope before and after the keys, then 4 inputs and 4 values per span
            const auto bezier = [](const double* k, double t) {
                const double u = 1.0 - t;
                return u * u * u * k[0] + 3.0 * u * u * t * k[1] + 3.0 * u * t * t * k[2] + t * t * t * k[3];
            };
            const double at = s(0), *span = p + 2, *last = p + op.param_count - 8;
            if (at <= span[0]) { *out = span[4] + (at - span[0]) * p[0]; break; }
            if (at >= last[3]) { *out = last[7] + (at - last[3]) * p[1]; break; }
            while (at >= span[3]) span += 8;
            double low = 0.0, high = 1.0;
            for (int i = 0; i < 50; ++i) {
                const double middle = 0.5 * (low + high);
                (bezier(span, middle) < at ? low : high) = middle;
            }
            *out = bezier(span + 4, 0.5 * (low + high));
            break;
        }
        case Code::pair_blend: {
            const int order = int(s(7));
            put(out, matrix_euler(quat_matrix(slerp(matrix_quat(euler_matrix(v(1), order)),
                                                    matrix_quat(euler_matrix(v(4), order)), s(0))), order));
            break;
        }
        case Code::axis_angle_euler: put(out, matrix_euler(axis_angle(v(1), s(0)))); break;
        case Code::aim_constraint: {    // params: kind of up vector
            bool followed = false;
            for (int i = 34; i + 11 <= n; i += 11) followed = followed || s(i + 10) != 0.0;
            if (!followed) {
                put(out, v(31));
                break;
            }
            const M4 pim = m(0), parent = minv(pim), other = m(2);
            const int kind = int(p[0]);
            const V3 here = point(v(7) + v(10) + v(13), parent), size = s(3) ? v(4) : V3{1, 1, 1};
            V3 aim = vector(average_point(in + 34, n - 34) - here, pim);
            const V3 up = norm(kind == 0   ? V3{0, 1, 0}
                               : kind == 1 ? other.row(3) - here
                               : kind == 2 ? vector(v(25), other)
                                           : v(25));
            // the direction goes into the space of the parent, the up vector through the transposed matrix and as it is
            aim = {aim.x * size.x, aim.y * size.y, aim.z * size.z};
            const V3 own_up = {dot(up, parent.row(0)), dot(up, parent.row(1)), dot(up, parent.row(2))};
            put(out, joint_euler(aim_turn(v(19), v(22), aim, own_up), v(16), s(1), 0, {}, v(28)));
            break;
        }
        case Code::root_on_curve: put(out, root_on_curve(in[0], m(1), m(2))); break;
        // ik: ikBlend, parent, effector translate, effector offset, .., stored rotates, joints
        case Code::ik_rp: {
            Joint joints[2] = {read_joint(in + 18), read_joint(in + 18 + kJointInputs)};
            V3 solved[2] = {v(12), v(15)};
            const M4 inside = minv(own_space(joints[0], m(1)));
            if (s(0) > 0.0) {
                solve_rp(point(m(6).row(3), inside), vector(vector(v(8), m(7)), inside), s(11), point(v(2), m(5)), joints,
                         solved);
            }
            put_blend(out, s(0) > 0.0 ? s(0) : 1.0, solved, in + 12, joints, 2);
            break;
        }
        case Code::ik_sc: {
            Joint joint = read_joint(in + 11);
            const V3 scale = joint.scale, at = m(6).row(3);
            V3 solved = v(8);
            const M4 inside = minv(own_space(joint, m(1)));
            if (s(0) > 0.0) {
                M4 handle = ortho(m(6));        // all but its own scale
                handle.m[12] = at.x, handle.m[13] = at.y, handle.m[14] = at.z;
                solve_sc(mmul(mmul(handle, m(7)), inside), point(v(2), m(5)), scale, joint, &solved);
            }
            put_blend(out, s(0) > 0.0 ? s(0) : 1.0, &solved, in + 8, &joint, 1);
            break;
        }
        case Code::ik_spline: {         // params: up axis, degree, knots. The weight never counts, like in ik.py
            const int count = op.out_count / 3, first = 17 + count * 3;
            std::vector<Joint> joints(count);
            std::vector<V3> solved(count);
            for (int i = 0; i < count; ++i) joints[i] = read_joint(in + first + i * kJointInputs);
            joints[0].translate = root_on_curve(in[6], m(1), joints[0].offset);
            const M4 inside = minv(own_space(joints[0], m(1)));
            std::vector<double> points(in[6], in[6] + points_in(6) * 3);
            for (size_t i = 0; i < points.size(); i += 3) put(&points[i], point(v3(&points[i]), inside));
            solve_spline({points.data(), points_in(6), p + 4, int(p[3])}, inside, point(v(2), m(5)), vector(v(9), m(7)),
                         vector(v(12), m(8)), v3(p), s(15), s(16), joints, solved.data());
            for (int i = 0; i < count; ++i) put(out + i * 3, solved[i]);
            break;
        }
        case Code::count: break;
        }
    }

    std::vector<int32_t> offsets_, slots_;
    std::vector<double> values_, params_, defaults_, limits_, result_;
    std::vector<uint8_t> changed_;
    std::vector<Op> ops_;
    std::vector<const double*> in_;
    std::string error_;
    bool pending_ = false;
};

}  // namespace mrig
