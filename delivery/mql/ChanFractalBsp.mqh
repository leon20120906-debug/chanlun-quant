// Formal L0 class-specific structure -> terminal proof -> endpoint fractal.
// Reads the dedicated non-executable contract; the retired BSP reader stays off.
#ifndef CHAN_FRACTAL_BSP_MQH
#define CHAN_FRACTAL_BSP_MQH

input bool ShowFractalBspSignals = true;
input color FractalBuyColor = clrRed;
input color FractalSellColor = clrLime;
input int FractalSignalFontSize = 9;
string g_fractalDisplayRevision = "";
datetime g_lastFractalFailureLog = 0;

string FractalObjectRoot()
{
   return "chan_fractal_" + _Symbol + "_" + IntegerToString(ChartID()) + "_";
}

void ClearFractalObjects(string keepPrefix = "")
{
   string root = FractalObjectRoot();
   for(int i = ObjectsTotal(0) - 1; i >= 0; i--)
   {
      string name = ObjectName(0, i);
      if(StringFind(name, root) == 0 && (keepPrefix == "" || StringFind(name, keepPrefix) != 0))
         ObjectDelete(0, name);
   }
}

bool FractalRefreshFailed()
{
   // A committed new structure must never keep an older generation's point.
   ClearFractalObjects();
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
      ClearFractalObjects();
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
      || GetJsonValue(json, "execution_allowed") != "false"
      || GetJsonValue(json, "formal_bsp") != "true"
      || GetJsonValue(json, "formal_completion") != "false"
      || GetJsonValue(json, "source_generation_revision") != g_cycleGenerationRevision)
      return FractalRefreshFailed();
   string revision = GetJsonValue(json, "revision");
   if(revision == "" || !GenerationMarkerUnchanged()) return FractalRefreshFailed();
   if(revision == g_fractalDisplayRevision) return true;
   string status = GetJsonValue(json, "status");
   if(status != "ok" && status != "unavailable") return FractalRefreshFailed();
   string markers = ExtractJsonArrayByKey(json, "markers");
   if(markers == "" && StringFind(json, "\"markers\"") < 0) return FractalRefreshFailed();

   // Validate every row before touching chart objects.
   string objects[];
   int count = 0, position = 0;
   while(true)
   {
      int start = StringFind(markers, "{", position);
      if(start < 0) break;
      int end = FindMatchingJsonChar(markers, start, 123, 125);
      if(end < 0) return FractalRefreshFailed();
      string row = StringSubstr(markers, start + 1, end - start - 1);
      position = end + 1;
      string code = GetJsonValue(row, "bsp_code");
      string side = GetJsonValue(row, "side");
      string state = GetJsonValue(row, "state");
      datetime signalTime = ParseDateTime(GetJsonValue(row, "signal_time"));
      datetime eventTime = ParseDateTime(GetJsonValue(row, "event_time"));
      datetime fractalTime = ParseDateTime(GetJsonValue(row, "fractal_confirmation_time"));
      double price = StringToDouble(GetJsonValue(row, "signal_price"));
      bool isBuy = code == "1B" || code == "2B" || code == "3B";
      bool isSell = code == "1S" || code == "2S" || code == "3S";
      if(status != "ok" || state != "TRIGGERED"
         || GetJsonValue(row, "replay_only") == "true"
         || !((isBuy && side == "buy") || (isSell && side == "sell"))
         || signalTime <= 0 || eventTime <= 0 || fractalTime < eventTime || signalTime < fractalTime
         || !MathIsValidNumber(price) || price <= 0)
         return FractalRefreshFailed();
      ArrayResize(objects, count + 1);
      objects[count++] = row;
   }

   string prefix = FractalObjectRoot() + StringSubstr(revision, 7, 16) + "_";
   for(int i = 0; i < count; i++)
   {
      string row = objects[i];
      string code = GetJsonValue(row, "bsp_code");
      bool isBuy = code == "1B" || code == "2B" || code == "3B";
      datetime stamp = ParseDateTime(GetJsonValue(row, "signal_time"));
      double price = StringToDouble(GetJsonValue(row, "signal_price"));
      color markerColor = isBuy ? FractalBuyColor : FractalSellColor;
      string arrow = prefix + IntegerToString(i) + "_arrow";
      string label = prefix + IntegerToString(i) + "_text";
      if((ObjectFind(0, arrow) < 0 && !ObjectCreate(0, arrow, OBJ_ARROW, 0, stamp, price))
         || (ObjectFind(0, label) < 0 && !ObjectCreate(0, label, OBJ_TEXT, 0, stamp, price)))
      {
         for(int k = ObjectsTotal(0) - 1; k >= 0; k--)
         {
            string failed = ObjectName(0, k);
            if(StringFind(failed, prefix) == 0) ObjectDelete(0, failed);
         }
         return FractalRefreshFailed();
      }
      ObjectSetInteger(0, arrow, OBJPROP_ARROWCODE, isBuy ? 233 : 234);
      ObjectSetInteger(0, arrow, OBJPROP_COLOR, markerColor);
      ObjectSetInteger(0, arrow, OBJPROP_WIDTH, 2);
      ObjectSetInteger(0, label, OBJPROP_COLOR, markerColor);
      ObjectSetInteger(0, label, OBJPROP_FONTSIZE, FractalSignalFontSize);
      ObjectSetInteger(0, label, OBJPROP_ANCHOR, isBuy ? ANCHOR_LEFT_UPPER : ANCHOR_LEFT_LOWER);
      ObjectSetString(0, label, OBJPROP_FONT, "KaiTi");
      string signalLabel = code == "1B" ? "一买" : code == "1S" ? "一卖"
         : code == "2B" ? "二买" : code == "2S" ? "二卖"
         : code == "3B" ? "三买" : "三卖";
      ObjectSetString(0, label, OBJPROP_TEXT, signalLabel + "（分型确认）");
      string tip = code + " signal=" + GetJsonValue(row, "signal_time") + " @ "
         + GetJsonValue(row, "signal_price") + " | endpoint=" + GetJsonValue(row, "event_time")
         + " @ " + GetJsonValue(row, "event_price");
      ObjectSetString(0, arrow, OBJPROP_TOOLTIP, tip);
      ObjectSetString(0, label, OBJPROP_TOOLTIP, tip);
   }
   if(!GenerationMarkerUnchanged())
   {
      for(int i = ObjectsTotal(0) - 1; i >= 0; i--)
      {
         string staged = ObjectName(0, i);
         if(StringFind(staged, prefix) == 0) ObjectDelete(0, staged);
      }
      return FractalRefreshFailed();
   }
   ClearFractalObjects(prefix);
   g_fractalDisplayRevision = revision;
   ChartRedraw();
   return true;
}
#endif
