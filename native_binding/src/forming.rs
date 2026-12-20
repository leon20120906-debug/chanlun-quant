//! Stateless sufficient check for an already ordered V66 blocker query.
//! Never retain rows or convert custom objects, reorder, drop or fill fields.
//! Anything outside this subset still goes to the Python validator.
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple};

const MAX_ROWS: usize = 16384;

fn strings(obj: &Bound<'_, PyAny>) -> bool {
    if let Ok(xs) = obj.downcast_exact::<PyList>() {
        return xs.len() <= 256 && xs.iter().all(|k| k.is_exact_instance_of::<PyString>());
    }
    if let Ok(xs) = obj.downcast_exact::<PyTuple>() {
        return xs.len() <= 256 && xs.iter().all(|k| k.is_exact_instance_of::<PyString>());
    }
    false
}

fn verify(rows: &Bound<'_, PyList>) -> Option<usize> {
    if !(193..=MAX_ROWS).contains(&rows.len()) {
        return None;
    }
    let py = rows.py();
    let idx = pyo3::intern!(py, "idx");
    let sure = pyo3::intern!(py, "is_sure");
    let direction = pyo3::intern!(py, "direction");
    let dir = pyo3::intern!(py, "dir");
    let declared = pyo3::intern!(py, "_v60_observation_explicit_source_fields");
    let missing = pyo3::intern!(py, "_v65_failed_breakout_missing_source_fields");
    let price_keys = [
        pyo3::intern!(py, "low"),
        pyo3::intern!(py, "high"),
        pyo3::intern!(py, "p1"),
        pyo3::intern!(py, "p2"),
    ];
    let mut confirmed = 0;
    let mut prior: Option<(i64, bool)> = None;
    for (position, obj) in rows.iter().enumerate() {
        let row = obj.downcast_exact::<PyDict>().ok()?;
        // Key equality must not invoke Python code.
        if row.len() > 256
            || !row
                .iter()
                .all(|(k, _)| k.is_exact_instance_of::<PyString>())
        {
            return None;
        }
        // Python omits only literal False. Never hide an interior gap.
        if !row
            .get_item(sure)
            .ok()??
            .downcast_exact::<PyBool>()
            .ok()?
            .is_true()
        {
            continue;
        }
        if position != confirmed {
            return None;
        }
        confirmed += 1;
        let key = row.get_item(idx).ok()??;
        let n = key.downcast_exact::<PyInt>().ok()?.extract::<i64>().ok()?;
        let up = match row
            .get_item(direction)
            .ok()??
            .downcast_exact::<PyString>()
            .ok()?
            .to_str()
            .ok()?
        {
            "up" => true,
            "down" => false,
            _ => return None,
        };
        if let Some((last, was_up)) = prior {
            if last.checked_add(1)? != n || was_up == up {
                return None;
            }
        }
        prior = Some((n, up));
        if let Some(d) = row.get_item(dir).ok()? {
            if !d.is_none() {
                let s = d.downcast_exact::<PyString>().ok()?.to_str().ok()?;
                if !s.is_empty() && !s.eq_ignore_ascii_case(if up { "up" } else { "down" }) {
                    return None;
                }
            }
        }
        let mut low = 0.0;
        for (i, k) in price_keys.iter().enumerate() {
            let x = row
                .get_item(*k)
                .ok()??
                .downcast_exact::<PyFloat>()
                .ok()?
                .value();
            if !x.is_finite() || (i == 1 && x < low) {
                return None;
            }
            if i == 0 {
                low = x;
            }
        }
        if let Some(v) = row.get_item(declared).ok()? {
            if !v.is_none() && !strings(&v) {
                return None;
            }
        }
        if let Some(v) = row.get_item(missing).ok()? {
            if !v.is_none()
                && !v.is_exact_instance_of::<PyBool>()
                && !v.is_exact_instance_of::<PyList>()
                && !v.is_exact_instance_of::<PyTuple>()
            {
                return None;
            }
        }
    }
    Some(confirmed)
}

#[pyfunction]
pub fn ordered_role_rows(value: &Bound<'_, PyAny>) -> Option<usize> {
    value.downcast_exact::<PyList>().ok().and_then(verify)
}
