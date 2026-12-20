//! One successful walk proves the existing typed, non-JSON admission test.
//! Unsupported input, depth, resource limit or non-finite number is a miss.
//! No decision, value, id, digest or reference survives a call.
use pyo3::prelude::*;
use pyo3::types::{
    PyBool, PyBytes, PyDict, PyFloat, PyFrozenSet, PyInt, PyList, PyString, PyTuple,
};
use std::collections::HashSet;

struct Walk {
    seen: HashSet<usize>,
    remaining: usize,
}

impl Walk {
    fn admit(&mut self, item: &Bound<'_, PyAny>, depth: usize) -> bool {
        if self.remaining == 0 || depth > 80 {
            return false;
        }
        self.remaining -= 1;
        if item.is_none()
            || item.is_exact_instance_of::<PyString>()
            || item.is_exact_instance_of::<PyInt>()
            || item.is_exact_instance_of::<PyBool>()
            || item.is_exact_instance_of::<PyBytes>()
        {
            return true;
        }
        if let Ok(x) = item.downcast_exact::<PyFloat>() {
            return x.value().is_finite();
        }
        // All live containers are owned by the root, with the GIL held,
        // and every iterator below is an exact builtin, never a callback.
        // As in Python the identity set also handles aliases and cycles.
        if self.seen.len() >= 1_048_576 {
            return false;
        }
        if !self.seen.insert(item.as_ptr() as usize) {
            return true;
        }
        if let Ok(d) = item.downcast_exact::<PyDict>() {
            return d
                .iter()
                .all(|(k, v)| self.admit(&k, depth + 1) && self.admit(&v, depth + 1));
        }
        if let Ok(l) = item.downcast_exact::<PyList>() {
            return l.iter().all(|x| self.admit(&x, depth + 1));
        }
        if let Ok(t) = item.downcast_exact::<PyTuple>() {
            return t.iter().all(|x| self.admit(&x, depth + 1));
        }
        if let Ok(f) = item.downcast_exact::<PyFrozenSet>() {
            return f.iter().all(|x| self.admit(&x, depth + 1));
        }
        false
    }
}

#[pyfunction]
pub fn plain_audit_input(value: &Bound<'_, PyAny>) -> bool {
    Walk {
        seen: HashSet::new(),
        remaining: 32 * 1024 * 1024,
    }
    .admit(value, 0)
}
