//! Private type-preserving comparisons for sealed local evidence only.
//! Runs synchronously under the GIL. No callbacks, object addresses, pickles,
//! floating-point conversion or process-wide data caches are used.
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBytes, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple};

struct Encoder {
    out: Vec<u8>,
    limit: usize,
    active: Vec<usize>,
}

impl Encoder {
    fn put(&mut self, data: &[u8]) -> Option<()> {
        if data.len() > self.limit.saturating_sub(self.out.len()) {
            return None;
        }
        self.out.try_reserve(data.len()).ok()?;
        self.out.extend_from_slice(data);
        Some(())
    }

    fn header(&mut self, kind: u8, n: usize) -> Option<()> {
        self.put(&[kind])?;
        self.put(&u32::try_from(n).ok()?.to_le_bytes())
    }

    // Prefix-free tags and lengths retain value types and insertion order.
    // Equal subobjects are compared by value. Reject cycles; aliases do not
    // shorten traversal and cannot bypass the original depth limit.
    fn visit(&mut self, obj: &Bound<'_, PyAny>) -> Option<()> {
        if self.active.len() > 96 {
            return None;
        }
        if let Ok(v) = obj.downcast_exact::<PyString>() {
            let s = v.to_str().ok()?.as_bytes();
            self.header(b's', s.len())?;
            return self.put(s);
        }
        if obj.is_none() {
            return self.put(b"n");
        }
        if obj.is_exact_instance_of::<PyInt>() {
            let val = obj.extract::<i64>().ok()?;
            self.put(b"i")?;
            return self.put(&val.to_le_bytes());
        }
        if let Ok(v) = obj.downcast_exact::<PyBool>() {
            return self.put(if v.is_true() { b"T" } else { b"F" });
        }
        if let Ok(v) = obj.downcast_exact::<PyFloat>() {
            let x = v.value();
            if !x.is_finite() {
                return None;
            }
            self.put(b"f")?;
            return self.put(&x.to_bits().to_le_bytes());
        }
        if let Ok(v) = obj.downcast_exact::<PyBytes>() {
            let b = v.as_bytes();
            self.header(b'b', b.len())?;
            return self.put(b);
        }
        let id = obj.as_ptr() as usize;
        if self.active.contains(&id) {
            return None;
        }
        self.active.push(id);
        if let Ok(d) = obj.downcast_exact::<PyDict>() {
            self.header(b'd', d.len())?;
            for (k, v) in d.iter() {
                self.visit(&k)?;
                self.visit(&v)?;
            }
        } else if let Ok(xs) = obj.downcast_exact::<PyList>() {
            self.header(b'l', xs.len())?;
            for x in xs.iter() {
                self.visit(&x)?;
            }
        } else if let Ok(xs) = obj.downcast_exact::<PyTuple>() {
            self.header(b't', xs.len())?;
            for x in xs.iter() {
                self.visit(&x)?;
            }
        } else {
            return None;
        }
        self.active.pop();
        Some(())
    }
}

#[pyfunction]
fn encode<'py>(value: &Bound<'py, PyAny>, limit: usize) -> Option<Bound<'py, PyBytes>> {
    let mut e = Encoder {
        out: Vec::new(),
        limit: limit.min(128 * 1024 * 1024),
        active: Vec::with_capacity(97),
    };
    e.put(b"DELTA1")?;
    e.visit(value)?;
    Some(PyBytes::new(value.py(), &e.out))
}

mod graph;
mod move_candidates;
mod proof_indices;
mod endpoints;
mod forming;
mod audit_values;

#[pymodule]
fn _candidate_binding(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(forming::ordered_role_rows, m)?)?;
    m.add_function(wrap_pyfunction!(audit_values::plain_audit_input, m)?)?;
    m.add_function(wrap_pyfunction!(encode, m)?)?;
    m.add_function(wrap_pyfunction!(move_candidates::move_candidates, m)?)?;
    m.add_function(wrap_pyfunction!(graph::plain, m)?)?;
    m.add_function(wrap_pyfunction!(graph::detached, m)?)?;
    m.add_function(wrap_pyfunction!(graph::detached_product, m)?)?;
    m.add_function(wrap_pyfunction!(graph::visible_events, m)?)?;
    m.add_function(wrap_pyfunction!(proof_indices::proof_positions, m)?)?;
    m.add_function(wrap_pyfunction!(endpoints::endpoint_index, m)?)?;
    Ok(())
}
