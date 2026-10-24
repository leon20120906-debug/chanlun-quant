//+------------------------------------------------------------------+
//| DrawChanSidepathCentersL0L4.mq5                                  |
//| Independent L0-L4 center renderer for the optimized sidepath.    |
//+------------------------------------------------------------------+
#property strict
#property indicator_chart_window
#property indicator_plots 0

#include "ChanMt5Common.mqh"

input bool ShowL0Centers = false;
input bool ShowL1Centers = true;
input bool ShowL2Centers = true;
input bool ShowL3Centers = false;
input bool ShowL4Centers = false;

input string L0CenterFile = "{SYMBOL}_KL_TYPE_K_1M_L0_centers.json";
input string L1CenterFile = "{SYMBOL}_KL_TYPE_K_1M_L1_centers.json";
input string L2CenterFile = "{SYMBOL}_KL_TYPE_K_1M_L2_centers.json";
input string L3CenterFile = "{SYMBOL}_KL_TYPE_K_1M_L3_centers.json";
input string L4CenterFile = "{SYMBOL}_KL_TYPE_K_1M_L4_centers.json";
input string GenerationFile = "{SYMBOL}_KL_TYPE_K_1M_generation.json";

input color L0CenterColor = clrSilver;
input color L1CenterColor = clrDodgerBlue;
input color L2CenterColor = clrOrange;
input color L3CenterColor = clrMediumSeaGreen;
input color L4CenterColor = clrMagenta;
input int CenterDisplayCount = 20;
input bool ShowCenterLabels = false;
input bool FillCenters = false;
input int RefreshSeconds = 30;
input bool RequireGenerationConsistency = true;
input bool DeleteObjectsOnRemove = true;

string g_expectedL0 = "";
string g_expectedL1 = "";
string g_expectedL2 = "";
string g_expectedL3 = "";
string g_expectedL4 = "";
string g_generationRevision = "";
string g_lastValidatedGenerationRevision = "";
datetime g_lastGenerationWarning = 0;
bool g_disabledCleanupL0 = false;
bool g_disabledCleanupL1 = false;
bool g_disabledCleanupL2 = false;
bool g_disabledCleanupL3 = false;
bool g_disabledCleanupL4 = false;

string CenterPrefix(string level)
{
   return ChanSafeFileToken(_Symbol) + "_" + ChanResolveLevelToken() + "_sidepath_center_" + level + "_";
}

void WarnCenterGeneration(string reason)
{
   datetime now = TimeCurrent();
   if(g_lastGenerationWarning == 0 || now - g_lastGenerationWarning >= 5)
   {
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] GENERATION_WAIT symbol=%s reason=%s", _Symbol, reason);
      g_lastGenerationWarning = now;
   }
}

string ProbeCenterRevision(string templateName)
{
   string json = "";
   string fileName = ChanResolveFallbackJsonFileName(ChanResolveTemplateFileName(templateName));
   if(ChanReadFilePrefix(fileName, 512, json))
   {
      string revision = ChanGetJsonValue(json, "revision");
      if(revision != "")
         return revision;
   }
   if(!ChanReadFileText(fileName, json))
      return "";
   return ChanGetJsonValue(json, "revision");
}

string ExtractJsonObjectByKey(string json, string key)
{
   string keyPattern = "\"" + key + "\"";
   int keyPos = StringFind(json, keyPattern);
   if(keyPos < 0) return "";
   int openPos = StringFind(json, "{", keyPos + StringLen(keyPattern));
   if(openPos < 0) return "";
   int closePos = ChanFindMatchingJsonChar(json, openPos, 123, 125);
   if(closePos < 0) return "";
   return StringSubstr(json, openPos + 1, closePos - openPos - 1);
}

bool PrepareCenterGeneration()
{
   if(!RequireGenerationConsistency)
      return true;
   string json = "";
   string fileName = ChanResolveTemplateFileName(GenerationFile);
   if(!ChanReadFileText(fileName, json))
   {
      WarnCenterGeneration("generation marker unavailable");
      return false;
   }
   if(ChanGetJsonValue(json, "schema_version") != "sidepath_mt5_generation_v1")
   {
      WarnCenterGeneration("invalid generation schema");
      return false;
   }
   string revisions = ExtractJsonObjectByKey(json, "center_level_revisions");
   string generationRevision = ChanGetJsonValue(json, "revision");
   string expectedL0 = ChanGetJsonValue(revisions, "L0");
   string expectedL1 = ChanGetJsonValue(revisions, "L1");
   string expectedL2 = ChanGetJsonValue(revisions, "L2");
   string expectedL3 = ChanGetJsonValue(revisions, "L3");
   string expectedL4 = ChanGetJsonValue(revisions, "L4");
   if(generationRevision == "" || expectedL0 == "" || expectedL1 == "" ||
      expectedL2 == "" || expectedL3 == "" || expectedL4 == "")
   {
      WarnCenterGeneration("generation revisions unavailable");
      return false;
   }

   // A generation revision is committed only after all five center files have
   // matched it.  Until then, keep the previous committed snapshot intact.
   if(generationRevision == g_lastValidatedGenerationRevision)
   {
      g_generationRevision = generationRevision;
      g_expectedL0 = expectedL0;
      g_expectedL1 = expectedL1;
      g_expectedL2 = expectedL2;
      g_expectedL3 = expectedL3;
      g_expectedL4 = expectedL4;
      return true;
   }

   if(ProbeCenterRevision(L0CenterFile) != expectedL0 ||
      ProbeCenterRevision(L1CenterFile) != expectedL1 ||
      ProbeCenterRevision(L2CenterFile) != expectedL2 ||
      ProbeCenterRevision(L3CenterFile) != expectedL3 ||
      ProbeCenterRevision(L4CenterFile) != expectedL4)
   {
      WarnCenterGeneration("center files are between generations");
      return false;
   }

   g_generationRevision = generationRevision;
   g_expectedL0 = expectedL0;
   g_expectedL1 = expectedL1;
   g_expectedL2 = expectedL2;
   g_expectedL3 = expectedL3;
   g_expectedL4 = expectedL4;
   g_lastValidatedGenerationRevision = generationRevision;
   return true;
}

int DeleteStaleCenterObjects(string prefix, int renderedCount, bool keepLabels)
{
   int deleted = 0;
   int total = ObjectsTotal(0, 0, -1);
   for(int objectPos = total - 1; objectPos >= 0; objectPos--)
   {
      string name = ObjectName(0, objectPos, 0, -1);
      if(StringFind(name, prefix) != 0)
         continue;
      string suffix = StringSubstr(name, StringLen(prefix));
      bool isRect = StringFind(suffix, "rect_") == 0;
      bool isLabel = StringFind(suffix, "label_") == 0;
      if(!isRect && !isLabel)
         continue;
      int tokenLength = isRect ? 5 : 6;
      int objectIndex = (int)StringToInteger(StringSubstr(suffix, tokenLength));
      if((isRect && objectIndex >= renderedCount) ||
         (isLabel && (!keepLabels || objectIndex >= renderedCount)))
      {
         if(ObjectDelete(0, name))
            deleted++;
      }
   }
   return deleted;
}

void DeleteCenterLevelObjects(string level)
{
   string prefix = CenterPrefix(level);
   ChanDeleteObjectsByPrefix(prefix);
   string metaName = ChanBuildMetaObjectName("DrawChanSidepathCenters", prefix, level);
   if(ObjectFind(0, metaName) >= 0)
      ObjectDelete(0, metaName);
}

void UpsertCenterRect(string name, datetime startTime, datetime endTime, double zd, double zg, color lineColor, bool isLiveTail)
{
   if(ObjectFind(0, name) < 0)
   {
      if(!ObjectCreate(0, name, OBJ_RECTANGLE, 0, startTime, zg, endTime, zd))
         return;
   }
   else
   {
      ObjectSetInteger(0, name, OBJPROP_TIME, 0, startTime);
      ObjectSetDouble(0, name, OBJPROP_PRICE, 0, zg);
      ObjectSetInteger(0, name, OBJPROP_TIME, 1, endTime);
      ObjectSetDouble(0, name, OBJPROP_PRICE, 1, zd);
   }
   ObjectSetInteger(0, name, OBJPROP_COLOR, lineColor);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, isLiveTail ? 2 : 1);
   ObjectSetInteger(0, name, OBJPROP_STYLE, isLiveTail ? STYLE_DASH : STYLE_DOT);
   ObjectSetInteger(0, name, OBJPROP_FILL, FillCenters);
   ObjectSetInteger(0, name, OBJPROP_BACK, true);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, false);
}

void UpsertCenterLabel(string name, string text, datetime anchorTime, double price, color textColor)
{
   if(ObjectFind(0, name) < 0)
   {
      if(!ObjectCreate(0, name, OBJ_TEXT, 0, anchorTime, price))
         return;
   }
   else
   {
      ObjectSetInteger(0, name, OBJPROP_TIME, 0, anchorTime);
      ObjectSetDouble(0, name, OBJPROP_PRICE, 0, price);
   }
   ObjectSetString(0, name, OBJPROP_TEXT, text);
   ObjectSetInteger(0, name, OBJPROP_COLOR, textColor);
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, 8);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
}

int CountCenterObjects(string inner)
{
   int count = 0;
   int p = 0;
   while(true)
   {
      int start = StringFind(inner, "{", p);
      if(start < 0) break;
      int finish = ChanFindMatchingJsonChar(inner, start, 123, 125);
      if(finish < 0) break;
      count++;
      p = finish + 1;
   }
   return count;
}

bool DrawCenterLevel(string level, bool enabled, string templateName, color lineColor)
{
   string prefix = CenterPrefix(level);
   if(!enabled)
   {
      bool cleanupDone = false;
      if(level == "L0") cleanupDone = g_disabledCleanupL0;
      else if(level == "L1") cleanupDone = g_disabledCleanupL1;
      else if(level == "L2") cleanupDone = g_disabledCleanupL2;
      else if(level == "L3") cleanupDone = g_disabledCleanupL3;
      else if(level == "L4") cleanupDone = g_disabledCleanupL4;
      if(!cleanupDone)
      {
         DeleteCenterLevelObjects(level);
         if(level == "L0") g_disabledCleanupL0 = true;
         else if(level == "L1") g_disabledCleanupL1 = true;
         else if(level == "L2") g_disabledCleanupL2 = true;
         else if(level == "L3") g_disabledCleanupL3 = true;
         else if(level == "L4") g_disabledCleanupL4 = true;
      }
      return false;
   }
   string fileName = ChanResolveFallbackJsonFileName(ChanResolveTemplateFileName(templateName));
   string metaName = ChanBuildMetaObjectName("DrawChanSidepathCenters", prefix, level);
   string fingerprint = fileName + "|" + IntegerToString((int)lineColor) + "|" +
      IntegerToString(CenterDisplayCount) + "|" + (FillCenters ? "1" : "0") + "|" +
      (ShowCenterLabels ? "1" : "0") + "|all_state_centers_preview_v1";
   string expectedRevision = "";
   if(level == "L0") expectedRevision = g_expectedL0;
   else if(level == "L1") expectedRevision = g_expectedL1;
   else if(level == "L2") expectedRevision = g_expectedL2;
   else if(level == "L3") expectedRevision = g_expectedL3;
   else if(level == "L4") expectedRevision = g_expectedL4;
   string cachedFingerprint = "";
   string cachedRevision = "";
   int cachedCount = 0;
   if(RequireGenerationConsistency && expectedRevision != "" &&
      ChanTryReadSlotMeta(metaName, cachedFingerprint, cachedRevision, cachedCount))
   {
      if(cachedFingerprint == fingerprint && cachedRevision == expectedRevision &&
         ChanSlotObjectsExist(prefix, cachedCount, "rect_"))
          return false;
   }

   string json = "";
   if(!ChanReadFileText(fileName, json))
      return false;
   string revision = ChanGetJsonValue(json, "revision");
   if(RequireGenerationConsistency &&
      (expectedRevision == "" || revision != expectedRevision))
   {
      WarnCenterGeneration("center file revision changed during draw");
      return false;
   }
   if(!RequireGenerationConsistency && revision != "" &&
      ChanTryReadSlotMeta(metaName, cachedFingerprint, cachedRevision, cachedCount))
   {
      if(cachedFingerprint == fingerprint && cachedRevision == revision &&
         ChanSlotObjectsExist(prefix, cachedCount, "rect_"))
         return false;
   }

   string inner = ChanExtractJsonArrayByKey(json, "centers");
   string previewInner = ChanExtractJsonArrayByKey(json, "preview_centers");
   if(previewInner != "")
   {
      if(inner != "") inner += ",";
      inner += previewInner;
   }
   int totalCenters = CountCenterObjects(inner);
   int skipCenters = CenterDisplayCount > 0 ? MathMax(0, totalCenters - CenterDisplayCount) : 0;
   int p = 0;
   int parsed = 0;
   int rendered = 0;
   while(CenterDisplayCount <= 0 || rendered < CenterDisplayCount)
   {
      int start = StringFind(inner, "{", p);
      if(start < 0) break;
      int finish = ChanFindMatchingJsonChar(inner, start, 123, 125);
      if(finish < 0) break;
      string obj = StringSubstr(inner, start + 1, finish - start - 1);
      p = finish + 1;
      parsed++;
      if(parsed <= skipCenters) continue;
      datetime t1 = ChanParseDateTime(ChanGetJsonValue(obj, "start_time"));
      datetime t2 = ChanParseDateTime(ChanGetJsonValue(obj, "end_time"));
      double zd = StringToDouble(ChanGetJsonValue(obj, "zd"));
      double zg = StringToDouble(ChanGetJsonValue(obj, "zg"));
      string lifecycleState = ChanGetJsonValue(obj, "lifecycle_state");
      bool isLiveTail = lifecycleState == "LIVE_TAIL_OPEN";
      if(t1 == 0 || t2 <= t1 || zg < zd) continue;
      UpsertCenterRect(prefix + "rect_" + IntegerToString(rendered), t1, t2, zd, zg, lineColor, isLiveTail);
      if(ShowCenterLabels)
      {
         string labelText = level + " center";
         if(isLiveTail)
            labelText += " [LIVE/REPAINT]";
         else if(lifecycleState == "LEFT_INSIDE_PARENT")
            labelText += " [LEFT]";
         else if(lifecycleState == "PARENT_BOUNDARY_NO_LEAVE")
            labelText += " [PARENT END]";
         UpsertCenterLabel(prefix + "label_" + IntegerToString(rendered), labelText, t1 + (t2 - t1) / 2, zg, lineColor);
      }
      rendered++;
   }
   DeleteStaleCenterObjects(prefix, rendered, ShowCenterLabels);
   ChanWriteSlotMeta(metaName, fingerprint, revision, rendered);
   PrintFormat("[SIDE_PATH_CENTER_RUNTIME] DRAW level=%s count=%d generation=%s", level, rendered, g_generationRevision);
   return true;
}

bool DrawAllSidepathCenters()
{
   if(!PrepareCenterGeneration())
      return false;
   bool changed = false;
   changed = DrawCenterLevel("L0", ShowL0Centers, L0CenterFile, L0CenterColor) || changed;
   changed = DrawCenterLevel("L1", ShowL1Centers, L1CenterFile, L1CenterColor) || changed;
   changed = DrawCenterLevel("L2", ShowL2Centers, L2CenterFile, L2CenterColor) || changed;
   changed = DrawCenterLevel("L3", ShowL3Centers, L3CenterFile, L3CenterColor) || changed;
   changed = DrawCenterLevel("L4", ShowL4Centers, L4CenterFile, L4CenterColor) || changed;
   if(changed) ChartRedraw();
   return changed;
}

int OnInit()
{
   IndicatorSetString(INDICATOR_SHORTNAME, "Chan Sidepath Centers L0-L4");
   PrintFormat("[SIDE_PATH_CENTER_RUNTIME] INIT symbol=%s", _Symbol);
   DrawAllSidepathCenters();
   if(RefreshSeconds > 0) EventSetTimer(MathMin(RefreshSeconds, 30));
   return INIT_SUCCEEDED;
}

int OnCalculate(const int rates_total, const int prev_calculated, const datetime &time[],
                const double &open[], const double &high[], const double &low[], const double &close[],
                const long &tick_volume[], const long &volume[], const int &spread[])
{
   return rates_total;
}

void OnTimer()
{
   DrawAllSidepathCenters();
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   if(reason == REASON_CHARTCHANGE)
   {
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] DEINIT symbol=%s reason=%d preserved=1", _Symbol, reason);
      return;
   }
   if(DeleteObjectsOnRemove)
   {
      DeleteCenterLevelObjects("L0");
      DeleteCenterLevelObjects("L1");
      DeleteCenterLevelObjects("L2");
      DeleteCenterLevelObjects("L3");
      DeleteCenterLevelObjects("L4");
      ChartRedraw();
   }
   PrintFormat("[SIDE_PATH_CENTER_RUNTIME] DEINIT symbol=%s reason=%d", _Symbol, reason);
}
