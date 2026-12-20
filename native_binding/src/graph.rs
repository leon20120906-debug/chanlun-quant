//! Synchronous helpers on native Python values. No data is retained after
//! the call. A custom type, unsupported key, depth or memory limit is a miss.
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple};
use std::collections::HashMap;

const MAX_ITEMS: usize = 2_000_000;
const MAX_CONTAINERS: usize = 125_000;
const MAX_DEPTH: usize = 64;

fn scalar(obj: &Bound<'_, PyAny>) -> bool {
    obj.is_none()
        || obj.is_exact_instance_of::<PyInt>()
        || obj.is_exact_instance_of::<PyString>()
        || obj.is_exact_instance_of::<PyBool>()
        || obj
            .downcast_exact::<PyFloat>()
            .is_ok_and(|f| f.value().is_finite())
}

fn simple(x: &Bound<'_, PyAny>, n: usize, left: &mut usize) -> Option<()> {
    *left = left.checked_sub(1)?;
    if scalar(x) {
        return Some(());
    }
    if n >= MAX_DEPTH {
        return None;
    }
    if let Ok(d) = x.downcast_exact::<PyDict>() {
        for (k, v) in d.iter() {
            if !scalar(&k) {
                return None;
            }
            simple(&v, n + 1, left)?;
        }
    } else if let Ok(v) = x.downcast_exact::<PyList>() {
        for elem in v.iter() {
            simple(&elem, n + 1, left)?;
        }
    } else {
        for elem in x.downcast_exact::<PyTuple>().ok()?.iter() {
            simple(&elem, n + 1, left)?;
        }
    }
    Some(())
}

#[pyfunction]
pub fn plain(value: &Bound<'_, PyAny>) -> bool {
    let mut left = MAX_ITEMS;
    simple(value, 0, &mut left).is_some()
}

struct Detached<'py> {
    // Identity is used only within a single GIL-held traversal of a live graph,
    // just as in copy.deepcopy. Cyclic or unsupported inputs use Python.
    copies: HashMap<usize, Bound<'py, PyAny>>,
    max_containers: usize,
    left: usize,
}
impl<'py> Detached<'py> {
    fn copy(&mut self, x: Bound<'py, PyAny>, depth: usize) -> Option<Bound<'py, PyAny>> {
        self.left = self.left.checked_sub(1)?;
        if scalar(&x) {
            return Some(x);
        }
        if depth >= MAX_DEPTH || self.copies.len() >= self.max_containers {
            return None;
        }
        let id = x.as_ptr() as usize;
        if let Some(v) = self.copies.get(&id) {
            return Some(v.clone());
        }
        let result = if let Ok(v) = x.downcast_exact::<PyDict>() {
            if v.len() > self.left {
                return None;
            }
            for (k, _) in v.iter() {
                if !scalar(&k)
                    && !k
                        .downcast_exact::<PyTuple>()
                        .is_ok_and(|t| t.len() <= 8 && t.iter().all(|z| scalar(&z)))
                {
                    return None;
                }
            }
            let new = v.copy().ok()?;
            for (k, value) in v.iter() {
                if !scalar(&value) {
                    new.set_item(k, self.copy(value, depth + 1)?).ok()?;
                }
            }
            self.left = self.left.checked_sub(v.len())?;
            new.into_any()
        } else if let Ok(v) = x.downcast_exact::<PyList>() {
            if v.len() > self.left {
                return None;
            }
            let new = PyList::empty(x.py());
            for obj in v.iter() {
                new.append(self.copy(obj, depth + 1)?).ok()?;
            }
            new.into_any()
        } else {
            let v = x.downcast_exact::<PyTuple>().ok()?;
            if v.len() > self.left {
                return None;
            }
            if v.iter().all(|z| scalar(&z)) {
                self.left = self.left.checked_sub(v.len())?;
                return Some(x);
            }
            let objects: Option<Vec<_>> = v.iter().map(|obj| self.copy(obj, depth + 1)).collect();
            let objects = objects?;
            if v.iter().zip(&objects).all(|(a, b)| a.is(b)) {
                return Some(x);
            }
            PyTuple::new(x.py(), objects).ok()?.into_any()
        };
        self.copies.insert(id, result.clone());
        Some(result)
    }
}

#[pyfunction]
pub fn detached<'py>(value: Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
    // Large start/edge maps used to exhaust the table part-way through,
    // discard its work, then copy everything again in Python. Allocate only
    // as needed and keep the existing small budget for all other calls.
    let wide = value.downcast_exact::<PyDict>().is_ok_and(|m| (1536..=32768).contains(&m.len()));
    Detached {
        copies: HashMap::new(),
        max_containers: if wide { 393_216 } else { MAX_CONTAINERS },
        left: if wide { 4_000_000 } else { MAX_ITEMS },
    }
    .copy(value, 0)
}

// A materialized level includes several views of the very same walks.
// Detach those views with one shared copy table. No table survives this call.
// This path has its own explicit cap, independent of the graph size.
#[pyfunction]
pub fn detached_product<'py>(value: Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
    value.downcast_exact::<PyDict>().ok()?;
    Detached {
        copies: HashMap::new(),
        max_containers: 262_144,
        left: 3_000_000,
    }
    .copy(value, 0)
}

fn visible(event: &Bound<'_, PyDict>, limit: i64) -> Option<bool> {
    let py = event.py();
    // Never invoke a custom key's hash/eq during the fast path.
    if !event
        .iter()
        .all(|(k, _)| k.is_exact_instance_of::<PyString>())
    {
        return None;
    }
    let mut max = -1;
    for name in [
        pyo3::intern!(py, "confirm_global_idx"),
        pyo3::intern!(py, "leave_global_idx"),
        pyo3::intern!(py, "cut_extreme_global_idx"),
        pyo3::intern!(py, "return_global_idx"),
    ] {
        if let Some(v) = event.get_item(name).ok()? {
            if !v.is_none() {
                max = max.max(v.downcast_exact::<PyInt>().ok()?.extract::<i64>().ok()?);
            }
        }
    }
    for name in [
        pyo3::intern!(py, "center_core_global_indices"),
        pyo3::intern!(py, "center_member_global_indices"),
    ] {
        let Some(v) = event.get_item(name).ok()? else {
            continue;
        };
        if v.is_none() {
            continue;
        }
        for i in v.downcast_exact::<PyList>().ok()?.iter() {
            max = max.max(i.downcast_exact::<PyInt>().ok()?.extract::<i64>().ok()?);
        }
    }
    Some(max <= limit)
}

#[pyfunction]
pub fn visible_events<'py>(
    values: &Bound<'py, PyAny>,
    through: &Bound<'py, PyAny>,
) -> Option<Bound<'py, PyList>> {
    let limit = through
        .downcast_exact::<PyInt>()
        .ok()?
        .extract::<i64>()
        .ok()?;
    let events = values.downcast_exact::<PyList>().ok()?;
    if events.len() > 4096 {
        return None;
    }
    let out = PyList::empty(values.py());
    for e in events.iter() {
        let event = e.downcast_exact::<PyDict>().ok()?;
        if visible(event, limit)? {
            out.append(event.copy().ok()?).ok()?;
        }
    }
    Some(out)
}
