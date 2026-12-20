//! Rebase and detach in the same visit. Only builtins, no cross-call state.
//! A failure anywhere discards the private result before Python restarts.
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBytes, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple};
use std::collections::HashMap;

#[derive(Clone, Copy)]
enum Field {
    Plain,
    Absolute,
    Relative,
    AbsoluteList,
    RelativeList,
}
struct Move {
    offset: i64,
    fields: HashMap<String, Field>,
    left: usize,
    containers: usize,
}
fn integer(x: &Bound<'_, PyAny>) -> Option<i64> {
    x.downcast_exact::<PyInt>().ok()?.extract::<i64>().ok()
}
impl Move {
    fn field(&mut self, key: &Bound<'_, PyAny>) -> Option<Field> {
        let name = key.downcast_exact::<PyString>().ok()?.to_str().ok()?;
        if name.len() > 192 {
            return None;
        }
        if let Some(v) = self.fields.get(name) {
            return Some(*v);
        }
        if self.fields.len() >= 512 {
            return None;
        }
        let f = if name.ends_with("_global_indices") {
            Field::AbsoluteList
        } else if name.ends_with("_global_idx") || name.ends_with("_seg_idx") {
            Field::Absolute
        } else if !name.ends_with("_candidate_relative_offset")
            && ["_idx", "_indices", "_offset", "_offsets", "_position"]
                .iter()
                .any(|s| name.ends_with(*s))
        {
            return None;
        } else {
            Field::Plain
        };
        self.fields.insert(name.to_owned(), f);
        Some(f)
    }
    fn copy<'py>(
        &mut self,
        x: Bound<'py, PyAny>,
        f: Field,
        depth: usize,
    ) -> Option<Bound<'py, PyAny>> {
        if depth > 64 {
            return None;
        }
        self.left = self.left.checked_sub(1)?;
        let py = x.py();
        match f {
            Field::Relative | Field::Absolute => {
                if x.is_none() && matches!(f, Field::Absolute) {
                    return Some(x);
                }
                let delta = if matches!(f, Field::Relative) {
                    self.offset
                } else {
                    0
                };
                return Some(
                    integer(&x)?
                        .checked_sub(delta)?
                        .into_pyobject(py)
                        .ok()?
                        .into_any(),
                );
            }
            Field::RelativeList | Field::AbsoluteList => {
                let a = x.downcast_exact::<PyList>().ok()?;
                self.containers = self.containers.checked_sub(1)?;
                self.left = self.left.checked_sub(a.len())?;
                let delta = if matches!(f, Field::RelativeList) {
                    self.offset
                } else {
                    0
                };
                let out = PyList::empty(py);
                for elem in a.iter() {
                    out.append(integer(&elem)?.checked_sub(delta)?).ok()?;
                }
                return Some(out.into_any());
            }
            Field::Plain => {}
        }
        if x.is_none()
            || x.is_exact_instance_of::<PyBool>()
            || x.is_exact_instance_of::<PyInt>()
            || x.is_exact_instance_of::<PyString>()
            || x.is_exact_instance_of::<PyBytes>()
            || x.downcast_exact::<PyFloat>()
                .is_ok_and(|v| v.value().is_finite())
        {
            return Some(x);
        }
        self.containers = self.containers.checked_sub(1)?;
        // The Python rebind creates a fresh container per occurrence, even
        // for an aliased input. Do not use the deepcopy identity table here.
        if let Ok(d) = x.downcast_exact::<PyDict>() {
            if d.len() > self.left {
                return None;
            }
            let dst = PyDict::new(py);
            for (k, v) in d.iter() {
                let kind = self.field(&k)?;
                let item = self.copy(v, kind, depth + 1)?;
                dst.set_item(k, item).ok()?;
            }
            Some(dst.into_any())
        } else if let Ok(a) = x.downcast_exact::<PyList>() {
            if a.len() > self.left {
                return None;
            }
            let dst = PyList::empty(py);
            for v in a.iter() {
                dst.append(self.copy(v, Field::Plain, depth + 1)?).ok()?;
            }
            Some(dst.into_any())
        } else {
            let a = x.downcast_exact::<PyTuple>().ok()?;
            if a.len() > self.left {
                return None;
            }
            let seq = a
                .iter()
                .map(|v| self.copy(v, Field::Plain, depth + 1))
                .collect::<Option<Vec<_>>>()?;
            Some(PyTuple::new(py, seq).ok()?.into_any())
        }
    }
}

#[pyfunction]
pub fn move_candidates<'py>(
    graph: &Bound<'py, PyAny>,
    offset: i64,
    indices: Vec<String>,
    relative_lists: Vec<String>,
    relative: Vec<String>,
) -> Option<Bound<'py, PyDict>> {
    let d = graph.downcast_exact::<PyDict>().ok()?;
    if !(1..=16384).contains(&offset) || d.len() > 16384 {
        return None;
    }
    let mut m = Move {
        offset,
        fields: HashMap::new(),
        left: 4_000_000,
        containers: 393_216,
    };
    for (names, kind) in [
        (indices, Field::AbsoluteList),
        (relative_lists, Field::RelativeList),
        (relative, Field::Relative),
    ] {
        for name in names {
            if m.fields.insert(name, kind).is_some() {
                return None;
            }
        }
    }
    let out = PyDict::new(d.py());
    for (k, items) in d.iter() {
        let start = integer(&k)?;
        if start < offset {
            continue;
        }
        let options = items.downcast_exact::<PyList>().ok()?;
        if options.is_empty() {
            continue;
        }
        if options.len() > m.left || !options.iter().all(|c| c.is_exact_instance_of::<PyDict>()) {
            return None;
        }
        out.set_item(start - offset, m.copy(items, Field::Plain, 0)?)
            .ok()?;
    }
    Some(out)
}
