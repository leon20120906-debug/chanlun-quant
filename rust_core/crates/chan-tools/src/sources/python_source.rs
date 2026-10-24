// Python 桥接数据源：执行 Python 脚本，从 stdout 读取 JSON 行。
// Python 脚本只需每行输出一个 JSON 对象（含 time/open/high/low/close/volume）。
//
// 示例 Python 脚本:
//   import yfinance as yf, json, sys
//   df = yf.download("0700.HK", period="7d", interval="1m")
//   for ts, row in df.iterrows():
//       print(json.dumps({"time": str(ts), "open": row.Open, "high": row.High,
//                         "low": row.Low, "close": row.Close, "volume": row.Volume}))
//       sys.stdout.flush()
use super::{DataSource, JsonSource};
use anyhow::Context;

pub struct PythonSource {
    script: String,       // Python 脚本内容或路径
    is_file: bool,        // true = 脚本文件路径, false = 内联脚本
    args: Vec<String>,    // 额外参数
}

impl PythonSource {
    /// 从 Python 脚本文件创建
    pub fn from_file(path: &str, args: Vec<String>) -> Self {
        Self {
            script: path.to_string(),
            is_file: true,
            args,
        }
    }

    /// 从内联 Python 代码创建
    pub fn from_inline(code: &str, args: Vec<String>) -> Self {
        Self {
            script: code.to_string(),
            is_file: false,
            args,
        }
    }
}

impl super::DataSource for PythonSource {
    fn name(&self) -> &str {
        "python"
    }

    fn read_all(&mut self) -> anyhow::Result<Vec<super::KlineRecord>> {
        let mut cmd = if self.is_file {
            let mut c = std::process::Command::new("python");
            c.arg(&self.script);
            c
        } else {
            let mut c = std::process::Command::new("python");
            c.arg("-c").arg(&self.script);
            c
        };

        for arg in &self.args {
            cmd.arg(arg);
        }

        // 设置环境变量
        cmd.env("PYTHONIOENCODING", "utf-8");
        cmd.env("PYTHONUNBUFFERED", "1");

        let mut child = cmd
            .stdout(std::process::Stdio::piped())
            .stderr(std::process::Stdio::inherit())
            .spawn()?;

        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| anyhow::anyhow!("无法获取 Python 进程 stdout"))?;

        let label = if self.is_file {
            format!("python:{}", self.script)
        } else {
            "python:inline".to_string()
        };

        let mut source = JsonSource::from_reader(stdout, &label);
        let records_result = source.read_all();
        drop(source);
        let records = match records_result {
            Ok(records) => records,
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(error);
            }
        };
        let status = child
            .wait()
            .with_context(|| format!("等待 {} 退出失败", label))?;
        if !status.success() {
            anyhow::bail!("{} 异常退出: {}", label, status);
        }
        Ok(records)
    }
}

#[cfg(test)]
mod tests {
    use super::{DataSource, PythonSource};
    use std::time::{Duration, Instant};

    #[test]
    fn invalid_output_kills_sleeping_provider_before_returning_parse_error() {
        let code = r#"import time
print("not-json", flush=True)
time.sleep(3)
"#;
        let mut source = PythonSource::from_inline(code, Vec::new());
        let started = Instant::now();
        let error = source
            .read_all()
            .expect_err("非法 JSON 必须立即失败并终止仍在运行的提供器");
        assert!(error.to_string().contains("expected ident"));
        assert!(started.elapsed() < Duration::from_secs(2));
    }

    #[test]
    fn partial_output_from_failed_provider_is_rejected() {
        let code = r#"import json
print(json.dumps({"time":"2026-10-01 09:30:00","open":1.0,"high":2.0,"low":0.5,"close":1.5,"volume":1.0}))
raise SystemExit(7)
"#;
        let mut source = PythonSource::from_inline(code, Vec::new());
        let error = source
            .read_all()
            .expect_err("非零退出的数据提供器不得返回部分成功结果");
        assert!(error.to_string().contains("异常退出"));
    }
}
