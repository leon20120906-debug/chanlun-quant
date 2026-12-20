// Shared L1 structure -> native L0/stroke proof -> endpoint fractal.
// Reads the dedicated non-executable contract; the retired BSP reader stays off.
#ifndef CHAN_FRACTAL_BSP_MQH
#define CHAN_FRACTAL_BSP_MQH

input bool ShowFractalBspSignals = true;
input bool ShowFractalBspWarnings = true;
// The background producer delivers the default desktop alert, even with the chart closed.
input bool EnableFractalBspAlerts = false; // Optional second channel on this chart
input int FractalBspAlertMaxAgeMinutes = 5;
input color FractalBuyColor = clrRed;
input color FractalSellColor = clrLime;
input color FractalWarningColor = clrOrange;
input int FractalSignalFontSize = 9;
string g_fractalDisplayRevision = "";
datetime g_lastFractalFailureLog = 0;
bool g_fractalAlertSnapshotInitialized = false;
string g_fractalInitialAlertTokens[];

bool FractalInitialAlertToken(string lane, string token, bool remember = false)
{
   string value = lane + "|" + token;
   for(int i = 0; i < ArraySize(g_fractalInitialAlertTokens); i++)
      if(g_fractalInitialAlertTokens[i] == value) return true;
   if(remember)
   {
      int size = ArraySize(g_fractalInitialAlertTokens);
      ArrayResize(g_fractalInitialAlertTokens, size + 1);
      g_fractalInitialAlertTokens[size] = value;
   }
   return false;
}

string FractalAlertGlobalKey(string lane, string token)
{
   int start = StringLen(token) > 32 ? StringLen(token) - 32 : 0;
   return "CFB_" + lane + "_" + StringSubstr(token, start);
}

void RegisterFractalAlert(string row, string state, string code,
                          datetime stamp, double price)
{
   if(!EnableFractalBspAlerts || (state != "TRIGGERED" && state != "WARNING")
      || GetJsonValue(row, "alert_eligible") != "true")
      return;
   string token = GetJsonValue(row, "alert_token");
   if(token == "") return;
   string lane = state == "WARNING" ? "W" : "F";
   if(!g_fractalAlertSnapshotInitialized)
   {
      FractalInitialAlertToken(lane, token, true);
      return;
   }
   if(FractalInitialAlertToken(lane, token) || TimeCurrent() <= 0) return;
   int age = (int)(TimeCurrent() - stamp);
   if(age < 0 || age > MathMax(1, FractalBspAlertMaxAgeMinutes) * 60) return;
   string key = FractalAlertGlobalKey(lane, token);
   if(GlobalVariableCheck(key)) return;
   if(GlobalVariableSet(key, (double)stamp) == 0) return;
   string kind = state == "WARNING" ? "预警" : "正式";
   Alert(StringFormat("[缠论%s] %s %s %s @ %s", kind, _Symbol, code,
                      TimeToString(stamp, TIME_DATE|TIME_MINUTES),
                      DoubleToString(price, _Digits)));
}

string FractalObjectRoot()
{
   return "chan_fractal_" + _Symbol + "_" + IntegerToString(ChartID()) + "_";
}

bool ClearFractalObjects(string keepPrefix = "")
{
   string root = FractalObjectRoot();
   if(keepPrefix == "")
   {
      InvalidateRenderCache(RenderCachePrefix("FB"));
      return ObjectsDeleteAll(0, root) > 0;
   }

   // Only this indicator's arrows and labels can belong to this prefix.
   // Never enumerate the thousands of historical trend lines on a signal refresh.
   bool changed = false;
   for(int k = 0; k < 2; k++)
   {
      int kind = k == 0 ? OBJ_ARROW : OBJ_TEXT;
      for(int i = ObjectsTotal(0, 0, kind) - 1; i >= 0; i--)
      {
         string name = ObjectName(0, i, 0, kind);
         if(StringFind(name, root) == 0 && StringFind(name, keepPrefix) != 0)
            changed = ObjectDelete(0, name) || changed;
      }
   }
   return changed;
}

bool FractalRefreshFailed()
{
   // A committed new structure must never keep an older generation's point.
   if(ClearFractalObjects())
      ChartRedraw();
   g_fractalDisplayRevision = "";
   datetime now = TimeLocal();
   if(g_lastFractalFailureLog == 0 || now - g_lastFractalFailureLog >= 30)
   {
      PrintFormat("[FRACTAL_SIGNAL] unavailable/invalid generation; markers cleared symbol=%s", _Symbol);
      g_lastFractalFailureLog = now;
   }
   return false;
}

bool RefreshFormalFractalSignals()
{
   if(!ShowFractalBspSignals || g_committedProfile != VER7_CANONICAL)
   {
      if(ClearFractalObjects())
         ChartRedraw();
      g_fractalDisplayRevision = "";
      return true;
   }
   string file = ResolveProfileSlotFileName(VER7_CANONICAL, "L0");
   if(StringFind(file, "_L0.json") < 0) return FractalRefreshFailed();
   StringReplace(file, "_L0.json", "_fractal_bsp.json");
   string json = "";
   if(!ReadJsonFileText(file, json)) return FractalRefreshFailed();
   if(GetJsonValue(json, "schema_version") != "mt5_fractal_bsp_v1"
      || GetJsonValue(json, "symbol") != _Symbol
      || GetJsonValue(json, "target_level") != "L1"
      || GetJsonValue(json, "analysis_path") != "v70_right_edge_live_bsp"
      || GetJsonValue(json, "execution_allowed") != "false"
      || GetJsonValue(json, "formal_bsp") != "true"
      || GetJsonValue(json, "formal_completion") != "false"
      || GetJsonValue(json, "source_generation_revision") != g_cycleGenerationRevision)
      return FractalRefreshFailed();
   string revision = GetJsonValue(json, "revision");
   if(revision == "" || !GenerationMarkerUnchanged()) return FractalRefreshFailed();
   if(revision == g_fractalDisplayRevision) return true;
   string root = FractalObjectRoot();
   string prefix = root + StringSubstr(revision, 7, 16) + "_";
   string cachePrefix = RenderCachePrefix("FB");
   string fingerprint = StringFormat(
      "live_fractal_v70|%s|%d|%d|%d|%d|%d",
      file, (int)FractalBuyColor, (int)FractalSellColor,
      (int)FractalWarningColor, FractalSignalFontSize, (int)ShowFractalBspWarnings);
   int cachedCount = 0;
   if(g_fractalAlertSnapshotInitialized && TrustCachedObjectsOnSwitch
      && TryReadRenderCache(cachePrefix, fingerprint, revision, cachedCount) &&
      (cachedCount == 0 ||
       (ObjectFind(0, prefix + IntegerToString(cachedCount - 1) + "_arrow") >= 0 &&
        ObjectFind(0, prefix + IntegerToString(cachedCount - 1) + "_text") >= 0)))
   {
      g_fractalDisplayRevision = revision;
      return true;
   }
   string status = GetJsonValue(json, "status");
   if(status != "ok" && status != "unavailable") return FractalRefreshFailed();
   string markerArrays[2];
   markerArrays[0] = ExtractJsonArrayByKey(json, "markers");
   markerArrays[1] = ExtractJsonArrayByKey(json, "warning_markers");
   if(markerArrays[0] == "" && StringFind(json, "\"markers\"") < 0)
      return FractalRefreshFailed();

   // Validate every row before touching chart objects.
   string objects[];
   int count = 0;
   for(int lane = 0; lane < 2; lane++)
   {
      int position = 0;
      while(true)
      {
         int start = StringFind(markerArrays[lane], "{", position);
         if(start < 0) break;
         int end = FindMatchingJsonChar(markerArrays[lane], start, 123, 125);
         if(end < 0) return FractalRefreshFailed();
         string row = StringSubstr(markerArrays[lane], start + 1, end - start - 1);
         position = end + 1;
         string code = GetJsonValue(row, "bsp_code");
         string side = GetJsonValue(row, "side");
         string state = GetJsonValue(row, "state");
         string targetLevel = GetJsonValue(row, "target_level");
         datetime signalTime = ParseDateTime(GetJsonValue(row, "signal_time"));
         datetime eventTime = ParseDateTime(GetJsonValue(row, "event_time"));
         double price = StringToDouble(GetJsonValue(row, "signal_price"));
         bool localPz = lane == 1 && (code == "L0_PZBC_B" || code == "L0_PZBC_S");
         bool isBuy = code == "1B" || code == "2B" || code == "3B" || code == "2B+3B"
            || (lane == 1 && (code == "PZBC_B" || code == "L0_PZBC_B"));
         bool isSell = code == "1S" || code == "2S" || code == "3S" || code == "2S+3S"
            || (lane == 1 && (code == "PZBC_S" || code == "L0_PZBC_S"));
         bool stateMatches = (lane == 0 && state == "TRIGGERED")
            || (lane == 1 && state == "WARNING");
         bool timeOrder = false;
         if(lane == 1)
         {
            datetime evidenceTime = ParseDateTime(GetJsonValue(row, "evidence_time"));
            timeOrder = eventTime > 0 && evidenceTime >= eventTime
               && signalTime >= evidenceTime;
            if(GetJsonValue(row, "formal_bsp") != "false"
               || GetJsonValue(row, "revocable") != "true")
               return FractalRefreshFailed();
         }
         else
         {
            datetime fractalTime = ParseDateTime(GetJsonValue(row, "fractal_confirmation_time"));
            datetime evidenceTime = ParseDateTime(GetJsonValue(row, "evidence_confirmation_time"));
            datetime confirmationTime = ParseDateTime(GetJsonValue(row, "confirmation_time"));
            timeOrder = eventTime > 0 && fractalTime >= eventTime
               && evidenceTime >= fractalTime && confirmationTime >= evidenceTime
               && signalTime >= confirmationTime;
            if(GetJsonValue(row, "formal_bsp") != "true")
               return FractalRefreshFailed();
         }
         if(status != "ok" || !stateMatches || targetLevel != (localPz ? "L0" : "L1")
            || GetJsonValue(row, "replay_only") == "true"
            || GetJsonValue(row, "execution_allowed") != "false"
            || !((isBuy && side == "buy") || (isSell && side == "sell"))
            || !timeOrder || !MathIsValidNumber(price) || price <= 0)
            return FractalRefreshFailed();
         bool include = lane == 0 || ShowFractalBspWarnings;
         if(include)
         {
            ArrayResize(objects, count + 1);
            objects[count] = row;
            count++;
         }
      }
   }

   if(!InvalidateRenderCache(cachePrefix))
      return FractalRefreshFailed();
   for(int i = 0; i < count; i++)
   {
      string row = objects[i];
      string code = GetJsonValue(row, "bsp_code");
      string state = GetJsonValue(row, "state");
      bool isBuy = GetJsonValue(row, "side") == "buy";
      datetime stamp = ParseDateTime(GetJsonValue(row, "signal_time"));
      double price = StringToDouble(GetJsonValue(row, "signal_price"));
      color markerColor = state == "WARNING" ? FractalWarningColor
         : isBuy ? FractalBuyColor : FractalSellColor;
      string arrow = prefix + IntegerToString(i) + "_arrow";
      string label = prefix + IntegerToString(i) + "_text";
      if((ObjectFind(0, arrow) < 0 && !ObjectCreate(0, arrow, OBJ_ARROW, 0, stamp, price))
         || (ObjectFind(0, label) < 0 && !ObjectCreate(0, label, OBJ_TEXT, 0, stamp, price)))
      {
         return FractalRefreshFailed();
      }
      ObjectSetInteger(0, arrow, OBJPROP_ARROWCODE, isBuy ? 233 : 234);
      ObjectSetInteger(0, arrow, OBJPROP_COLOR, markerColor);
      ObjectSetInteger(0, arrow, OBJPROP_WIDTH, state == "TRIGGERED" ? 2 : 1);
      ObjectSetInteger(0, label, OBJPROP_COLOR, markerColor);
      ObjectSetInteger(0, label, OBJPROP_FONTSIZE, FractalSignalFontSize);
      ObjectSetInteger(0, label, OBJPROP_ANCHOR, isBuy ? ANCHOR_LEFT_UPPER : ANCHOR_LEFT_LOWER);
      ObjectSetString(0, label, OBJPROP_FONT, "KaiTi");
      string signalLabel = code == "L0_PZBC_B" ? "L0 盘背买" : code == "L0_PZBC_S" ? "L0 盘背卖"
         : code == "PZBC_B" ? "L1 盘背买" : code == "PZBC_S" ? "L1 盘背卖"
         : code == "1B" ? "一买" : code == "1S" ? "一卖"
         : code == "2B" ? "二买" : code == "2S" ? "二卖"
         : code == "3B" ? "三买" : code == "3S" ? "三卖" : code;
      string laneLabel = state == "WARNING" ? "预警" : "正式";
      ObjectSetString(0, label, OBJPROP_TEXT, signalLabel + "（" + laneLabel + "）");
      string tip = code + " signal=" + GetJsonValue(row, "signal_time") + " @ "
         + GetJsonValue(row, "signal_price") + " | endpoint=" + GetJsonValue(row, "event_time")
         + " @ " + GetJsonValue(row, "event_price");
      ObjectSetString(0, arrow, OBJPROP_TOOLTIP, tip);
      ObjectSetString(0, label, OBJPROP_TOOLTIP, tip);
   }
   if(!GenerationMarkerUnchanged())
   {
      return FractalRefreshFailed();
   }
   ClearFractalObjects(prefix);
   WriteRenderCache(cachePrefix, fingerprint, revision, count);
   g_fractalDisplayRevision = revision;
   for(int i = 0; i < count; i++)
   {
      string alertRow = objects[i];
      RegisterFractalAlert(
         alertRow,
         GetJsonValue(alertRow, "state"),
         GetJsonValue(alertRow, "bsp_code"),
         ParseDateTime(GetJsonValue(alertRow, "signal_time")),
         StringToDouble(GetJsonValue(alertRow, "signal_price"))
      );
   }
   g_fractalAlertSnapshotInitialized = true;
   ChartRedraw();
   return true;
}
#endif
