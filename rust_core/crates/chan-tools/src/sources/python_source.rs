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

        let child = cmd
            .stdout(std::process::Stdio::piped())
            .stderr(std::process::Stdio::inherit())
            .spawn()?;

        let stdout = child.stdout.ok_or_else(|| anyhow::anyhow!("无法获取 Python 进程 stdout"))?;

        let label = if self.is_file {
            format!("python:{}", self.script)
        } else {
            "python:inline".to_string()
        };

        let mut source = JsonSource::from_reader(stdout, &label);
        let records = source.read_all()?;
        Ok(records)
    }
}
