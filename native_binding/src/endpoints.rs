//! Per-build range summaries for the unrestricted legacy endpoint loop.
//! No candidate, witness, decision or subsequent frame is held by the index.
//! The only batched rejection is the pre-existing non-extreme endpoint gate.
use pyo3::prelude::*;
use pyo3::types::{PyFloat, PyList};

const LIMIT: usize = 16384;
const INF: f64 = f64::INFINITY;
// Left wins equal extrema, including oppositely signed zeros.
fn smaller(a: f64, b: f64) -> f64 {
    if b < a {
        b
    } else {
        a
    }
}
fn larger(a: f64, b: f64) -> f64 {
    if b > a {
        b
    } else {
        a
    }
}

#[derive(Clone, Copy)]
struct Summary {
    low: f64,
    high: f64,
    bottom: f64,
    top: f64,
    owner_top: f64,
    owner_bottom: f64,
    mins: [f64; 2],
    maxs: [f64; 2],
}
impl Summary {
    fn empty() -> Self {
        Self {
            low: INF,
            high: -INF,
            bottom: INF,
            top: -INF,
            owner_top: -INF,
            owner_bottom: INF,
            mins: [INF; 2],
            maxs: [-INF; 2],
        }
    }
    fn extend(&mut self, r: &Summary) {
        self.low = smaller(self.low, r.low);
        self.high = larger(self.high, r.high);
        self.bottom = smaller(self.bottom, r.bottom);
        self.top = larger(self.top, r.top);
        self.owner_top = larger(self.owner_top, r.owner_top);
        self.owner_bottom = smaller(self.owner_bottom, r.owner_bottom);
        for i in 0..2 {
            self.mins[i] = smaller(self.mins[i], r.mins[i]);
            self.maxs[i] = larger(self.maxs[i], r.maxs[i]);
        }
    }
}

struct Node {
    span: Summary,
    prices: [Vec<f64>; 2],
}

impl Node {
    fn empty() -> Self {
        Self {
            span: Summary::empty(),
            prices: [vec![], vec![]],
        }
    }
    fn join(left: &Self, right: &Self) -> Self {
        let mut parent = Self::empty();
        parent.span = left.span;
        parent.span.extend(&right.span);
        for par in 0..2 {
            let (a, b) = (&left.prices[par], &right.prices[par]);
            let values = &mut parent.prices[par];
            values.reserve(a.len() + b.len());
            let (mut i, mut j) = (0, 0);
            while i < a.len() && j < b.len() {
                if a[i] <= b[j] {
                    values.push(a[i]);
                    i += 1;
                } else {
                    values.push(b[j]);
                    j += 1;
                }
            }
            values.extend_from_slice(&a[i..]);
            values.extend_from_slice(&b[j..]);
        }
        parent
    }
}

#[pyclass(frozen, module = "chan_recursive_engine.pipeline._candidate_binding")]
pub struct EndpointIndex {
    n: usize,
    base: usize,
    tree: Vec<Node>,
    p1: Vec<f64>,
    p2: Vec<f64>,
    eps: f64,
}

// End, skipped favourable ends and the ten exact inclusive extrema.
// At most half of LIMIT plus a trailing sentinel is ever sent to Python.
type Frame = (
    usize,
    usize,
    f64,
    f64,
    f64,
    f64,
    f64,
    f64,
    f64,
    f64,
    f64,
    f64,
);
struct Query {
    start: usize,
    parity: usize,
    up: bool,
    first: f64,
    third: f64,
    first_lo: f64,
    first_hi: f64,
    state: Summary,
    rejects: usize,
    out: Vec<Frame>,
    tested: usize,
    skipped: usize,
    skipped_nodes: usize,
}
impl Query {
    fn push(&mut self, end: usize) {
        let s = &self.state;
        self.out.push((
            end,
            self.rejects,
            s.low,
            s.high,
            s.bottom,
            s.top,
            smaller(self.third, s.mins[self.parity]),
            larger(self.third, s.maxs[self.parity]),
            s.mins[self.parity],
            s.maxs[self.parity],
            s.owner_top,
            s.owner_bottom,
        ));
        self.rejects = 0;
    }
}
impl EndpointIndex {
    fn range(&self, i: usize, lo: usize, hi: usize, q: &mut Query) {
        if hi <= q.start + 3 || lo >= self.n {
            return;
        }
        let node = &self.tree[i];
        if lo >= q.start + 3 {
            let b = &node.span;
            let p = q.parity;
            // A node containing no price that passes the original favourable
            // movement test has no diagnostics and contributes only extrema.
            let none = if q.up {
                b.maxs[p] - q.first <= self.eps
            } else {
                -(b.mins[p] - q.first) <= self.eps
            };
            // The first endpoint can never recover once exceeded. The last
            // cannot span the range if *both* its endpoints fall short of
            // an already seen extreme. Every further extension only widens it.
            let excluded = if q.up {
                q.first_lo - q.state.bottom > self.eps && q.state.top - b.top > self.eps
            } else {
                q.state.top - q.first_hi > self.eps && b.bottom - q.state.bottom > self.eps
            };
            if none || excluded {
                if !none {
                    let prices = &node.prices[p];
                    // Compare differences, rather than adding epsilon to a
                    // price, to preserve Python rounding at the boundary.
                    q.rejects += if q.up {
                        prices.len() - prices.partition_point(|v| *v - q.first <= self.eps)
                    } else {
                        prices.partition_point(|v| -(*v - q.first) > self.eps)
                    };
                }
                q.state.extend(b);
                q.skipped += hi.min(self.n) - lo;
                q.skipped_nodes += 1;
                return;
            }
            if hi - lo == 1 {
                q.state.extend(b);
                q.tested += 1;
                // At this point the only nonempty parity is the start parity.
                // Recheck the fallback endpoint condition after extending.
                let s = &q.state;
                let (a, z) = if q.up {
                    (s.bottom, s.top)
                } else {
                    (s.top, s.bottom)
                };
                let strict_start = (q.first - a).abs() <= self.eps;
                let strict_end = (self.p2[lo] - z).abs() <= self.eps;
                let first_span = (q.first_lo - s.bottom).abs() <= self.eps
                    && (q.first_hi - s.top).abs() <= self.eps;
                let last_span =
                    (b.bottom - s.bottom).abs() <= self.eps && (b.top - s.top).abs() <= self.eps;
                if strict_start || strict_end || first_span || last_span {
                    q.push(lo);
                } else {
                    q.rejects += 1;
                }
                return;
            }
        }
        let mid = lo + (hi - lo) / 2;
        self.range(i * 2, lo, mid, q);
        self.range(i * 2 + 1, mid, hi, q);
    }
}
#[pymethods]
impl EndpointIndex {
    fn scan(&self, start: usize, up: bool) -> Option<(Vec<Frame>, usize, usize, usize)> {
        if start >= self.n {
            return None;
        }
        if self.n - start < 3 {
            return Some((vec![], 0, 0, 0));
        }
        let mut s = self.tree[self.base + start].span;
        let first_lo = s.bottom;
        let first_hi = s.top;
        // An entry row is not a potential non-entry physical extreme owner.
        s.owner_top = -INF;
        s.owner_bottom = INF;
        s.extend(&self.tree[self.base + start + 1].span);
        s.extend(&self.tree[self.base + start + 2].span);
        s.mins = [INF; 2];
        s.maxs = [-INF; 2];
        let mut q = Query {
            start,
            parity: start & 1,
            up,
            first: self.p1[start],
            third: self.p2[start + 2],
            first_lo,
            first_hi,
            state: s,
            rejects: 0,
            out: Vec::new(),
            skipped: 0,
            tested: 0,
            skipped_nodes: 0,
        };
        // Even a losing third point sets the three-row prefix.
        q.push(start + 2);
        self.range(1, 0, self.base, &mut q);
        if q.rejects != 0 {
            q.push(self.n);
        }
        Some((q.out, q.tested, q.skipped, q.skipped_nodes))
    }
}

fn vector(obj: &Bound<'_, PyAny>, n: usize) -> Option<Vec<f64>> {
    let l = obj.downcast_exact::<PyList>().ok()?;
    if l.len() != n {
        return None;
    }
    l.iter()
        .map(|x| x.downcast_exact::<PyFloat>().ok().map(|v| v.value()))
        .collect()
}

#[pyfunction]
pub fn endpoint_index(data: &Bound<'_, PyAny>, epsilon: f64) -> Option<EndpointIndex> {
    let seq = data.downcast_exact::<PyList>().ok()?;
    if seq.len() != 8 || !epsilon.is_finite() || epsilon < 0.0 {
        return None;
    }
    let n = seq.get_item(0).ok()?.downcast_exact::<PyList>().ok()?.len();
    if !(3..=LIMIT).contains(&n) {
        return None;
    }
    let cols = seq
        .iter()
        .map(|x| vector(&x, n))
        .collect::<Option<Vec<_>>>()?;
    if cols[..6].iter().flatten().any(|v| !v.is_finite())
        || cols[6].iter().any(|v| !v.is_finite() && *v != -INF)
        || cols[7].iter().any(|v| !v.is_finite() && *v != INF)
    {
        return None;
    }
    let m = n.next_power_of_two();
    let mut tree: Vec<Node> = (0..2 * m).map(|_| Node::empty()).collect();
    for j in 0..n {
        let x = &mut tree[m + j];
        let s = &mut x.span;
        s.low = cols[0][j];
        s.high = cols[1][j];
        s.bottom = cols[4][j];
        s.top = cols[5][j];
        if s.bottom != smaller(cols[2][j], cols[3][j]) || s.top != larger(cols[2][j], cols[3][j]) {
            return None;
        }
        s.owner_top = cols[6][j];
        s.owner_bottom = cols[7][j];
        let parity = j & 1;
        x.prices[parity].push(cols[3][j]);
        s.mins[parity] = cols[3][j];
        s.maxs[parity] = cols[3][j];
    }
    for i in (1..m).rev() {
        tree[i] = Node::join(&tree[i * 2], &tree[i * 2 + 1]);
    }
    let mut columns = cols.into_iter().skip(2);
    Some(EndpointIndex {
        n,
        base: m,
        tree,
        p1: columns.next()?,
        p2: columns.next()?,
        eps: epsilon,
    })
}
