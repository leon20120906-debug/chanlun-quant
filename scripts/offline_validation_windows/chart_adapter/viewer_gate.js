  function validate(dataset, requireComplete = true) {
    const historical = dataset.schema_version === "v66_perf9_historical_geometry_preview_v1";
    const provenance = dataset.provenance, run = dataset.currentRun;
    assert(provenance && dataset.geometryQA.passed === true && run.phase === dataset.run, "数据身份或图形核对失败");
    if (historical) {
      assert(dataset.run === "historical_perf9" && provenance.historicalGeometrySha256 &&
        provenance.currentFullAccepted === true && run.acceptanceCategory === "historical_preview", "历史预览证据不完整");
    } else {
      assert(dataset.schema_version === "v66_windows_verified_geometry_v1" &&
        provenance.independentAccepted === true && run.acceptanceCategory === "independent_passed" &&
        provenance.runtimeProfile.profileId === dataset.run &&
        /^[0-9a-f]{64}$/.test(provenance.runtimeProfile.profileSha256) &&
        provenance.savedVerifierChecks === 35 + 10 * dataset.levels.filter(level => level.classified).length,
        "本机独立核验或配置不完整");
      assert(Number.isFinite(run.processWallSeconds) && run.processWallSeconds >= run.totalSeconds &&
        Number.isFinite(run.processCpuSeconds) && run.processCpuSeconds > 0 &&
        Number.isSafeInteger(run.processPeakWorkingSetBytes) && run.processPeakWorkingSetBytes > 0,
        "完整进程数据不完整");
    }
    assert(dataset.sourceRows.length === dataset.sourceCount && dataset.sourceCount > 0, "完整来源数量不匹配");
    assert(dataset.levels.length === 5 && dataset.levels.every((level, index) => level.level === levels[index]), "缺少按序的五级记录");
    if (requireComplete) assert(dataset.completeFiveLevels === true && dataset.levels.every(level => level.availability === "extracted"), "五级图形记录不完整");
    assert(Number.isFinite(run.coreBuildSeconds) && run.coreBuildSeconds > 0 &&
      Number.isFinite(run.totalSeconds) && run.totalSeconds >= run.coreBuildSeconds &&
      dataset.levels.every(level => run.formalLevelCounts[level.level] === level.formal.length),
      "耗时或各级正式数量不匹配");
    const terminal = dataset.levels[4];
    assert(!terminal.classified && terminal.units.length === 0, "L4 只能包含终端正式投影");
    for (const level of dataset.levels) {
      for (const row of level.formal) assert(row.confirmed === true, "发现未确认的正式线段");
      for (const unit of level.units) {
        if (unit.type === "boundary_pending") assert(unit.confirmed === false && unit.completion === "forming", "生成中状态有误");
        if (unit.type === "walk") assert(unit.confirmed === true && unit.completion === "complete", "完成状态有误");
      }
    }
    return true;
  }