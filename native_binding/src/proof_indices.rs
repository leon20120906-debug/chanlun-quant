//! Read only explicit proof positions, without copying full evidence trees.
//! The native lane only accepts exact builtins and a bounded walk. An
//! unsupported row invalidates the whole batch; the caller then runs Python.
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBytes, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple};
use std::collections::HashSet;

struct Scan {
    keys: HashSet<String>,
    left: usize,
    output_left: usize,
    result: Vec<i64>,
}

impl Scan {
    fn visit(&mut self, x: &Bound<'_, PyAny>, wanted: bool, depth: usize) -> Option<()> {
        if depth > 64 {
            return None;
        }
        self.left = self.left.checked_sub(1)?;
        if x.is_exact_instance_of::<PyInt>() || x.is_exact_instance_of::<PyBool>() {
            if wanted {
                self.output_left = self.output_left.checked_sub(1)?;
                let idx = if let Ok(b) = x.downcast_exact::<PyBool>() {
                    i64::from(b.is_true())
                } else {
                    x.extract::<i64>().ok()?
                };
                self.result.try_reserve(1).ok()?;
                self.result.push(idx);
            }
        } else if x.is_none()
            || x.is_exact_instance_of::<PyString>()
            || x.is_exact_instance_of::<PyFloat>()
            || x.is_exact_instance_of::<PyBytes>()
        {
            return Some(());
        } else if let Ok(d) = x.downcast_exact::<PyDict>() {
            if d.len() > self.left {
                return None;
            }
            for (k, v) in d.iter() {
                let name = k.downcast_exact::<PyString>().ok()?.to_str().ok()?;
                let source = name.ends_with("_seg_idx")
                    || name.ends_with("_global_idx")
                    || self.keys.contains(name);
                self.visit(&v, source, depth + 1)?;
            }
        } else if let Ok(a) = x.downcast_exact::<PyList>() {
            if a.len() > self.left {
                return None;
            }
            for v in a.iter() {
                self.visit(&v, wanted, depth + 1)?;
            }
        } else if let Ok(a) = x.downcast_exact::<PyTuple>() {
            if a.len() > self.left {
                return None;
            }
            for v in a.iter() {
                self.visit(&v, wanted, depth + 1)?;
            }
        } else {
            return None;
        }
        Some(())
    }
}

#[pyfunction]
pub fn proof_positions(rows: &Bound<'_, PyAny>, keys: Vec<String>) -> Option<Vec<Vec<i64>>> {
    let data = rows.downcast_exact::<PyList>().ok()?;
    if data.len() > 16384 || keys.len() > 128 {
        return None;
    }
    let mut scan = Scan {
        keys: keys.into_iter().collect(),
        left: 4_000_000,
        output_left: 1_000_000,
        result: vec![],
    };
    let mut out = Vec::with_capacity(data.len());
    for evidence in data.iter() {
        scan.visit(&evidence, false, 0)?;
        scan.result.sort_unstable();
        scan.result.dedup();
        out.push(std::mem::take(&mut scan.result));
    }
    Some(out)
}
