//+------------------------------------------------------------------+
//| DrawChanSegments.mq5                                             |
//| Draws Chan L0/L1/L2 segments only from MT5 JSON files.            |
//+------------------------------------------------------------------+
#property strict
#property indicator_chart_window
#property indicator_plots 0

#include "ChanMt5Common.mqh"

input string JsonFileName1 = "{SYMBOL}_KL_TYPE_K_1M_L0.json";
input string Prefix1       = "seg_l0_";
input color  DefaultColor1 = clrSilver;
input int    LineWidth1    = 1;
input ENUM_LINE_STYLE LineStyle1 = STYLE_SOLID;

input string JsonFileName2 = "{SYMBOL}_KL_TYPE_K_1M_L1.json";
input string Prefix2       = "seg_l1_";
input color  DefaultColor2 = clrYellow;
input int    LineWidth2    = 2;
input ENUM_LINE_STYLE LineStyle2 = STYLE_SOLID;

input string JsonFileName3 = "{SYMBOL}_KL_TYPE_K_1M_L2.json";
input string Prefix3       = "seg_l2_";
input color  DefaultColor3 = clrWhite;
input int    LineWidth3    = 3;
input ENUM_LINE_STYLE LineStyle3 = STYLE_SOLID;

input ENUM_LINE_STYLE IncompleteLineStyle = STYLE_DASH;
input int    IncompleteLineWidth = 1;
input bool   UseFullHistoryL0L1 = false;
input int    RefreshSeconds = 1800;
input bool   TrustCachedObjectsOnSwitch = true;
input int    RevisionProbeBytes = 2048;

string g_lastRevision1 = "";
string g_lastRevision2 = "";
string g_lastRevision3 = "";
int g_drawStage = 0;

string BuildSegmentSlotPrefix(string basePrefix, string slotName)
{
   string prefix = ChanTrim(basePrefix);
   if(StringLen(prefix) == 0)
      prefix = "seg_" + slotName + "_";
   // Use an independent namespace so this split indicator does not fight with
   // legacy DrawChanLinesv1/v2 objects that use the same visual prefixes.
   return ChanSafeFileToken(_Symbol) + "_" + ChanResolveLevelToken() + "_segonly_" + prefix + slotName + "_";
}

string BuildSegmentRenderFingerprint(string fileName, string actualPrefix, color lineColor, int lineWidth, ENUM_LINE_STYLE lineStyle)
{
   return fileName + "|" + actualPrefix + "|" + IntegerToString((int)lineColor) + "|"
      + IntegerToString(lineWidth) + "|" + IntegerToString((int)lineStyle) + "|"
      + IntegerToString((int)IncompleteLineStyle) + "|" + IntegerToString(IncompleteLineWidth);
}

string ResolveSegmentSlotJsonFileName(const string slotName, const string templateText)
{
   string resolved = ChanResolveTemplateFileName(templateText);
   if(!UseFullHistoryL0L1)
      return ChanResolveFallbackJsonFileName(resolved);

   string alt = resolved;
   if(slotName == "L0")
   {
      if(StringFind(alt, "_L0.json") >= 0)
      {
         StringReplace(alt, "_L0.json", "_L0_full.json");
         return ChanResolveFallbackJsonFileName(alt);
      }
      return ChanResolveFallbackJsonFileName(resolved);
   }
   if(slotName == "L1")
   {
      if(StringFind(alt, "_combined.json") >= 0)
      {
         StringReplace(alt, "_combined.json", "_combined_full.json");
         return ChanResolveFallbackJsonFileName(alt);
      }
      if(StringFind(alt, "_L1.json") >= 0)
      {
         StringReplace(alt, "_L1.json", "_L1_full.json");
         return ChanResolveFallbackJsonFileName(alt);
      }
      return ChanResolveFallbackJsonFileName(resolved);
   }
   return ChanResolveFallbackJsonFileName(resolved);
}

int FindSegmentArrayPosition(string json)
{
   int segPos = StringFind(json, "\"segments\"");
   if(segPos < 0) segPos = StringFind(json, "\"final_segments\"");
   if(segPos < 0) segPos = StringFind(json, "\"final_l1_segments\"");
   if(segPos < 0) segPos = StringFind(json, "\"final_l2_segments\"");
   return segPos;
}

bool DrawSegmentsFromJsonSlot(const string slotName, const string jsonFileName, const string prefix, const color lineColor, const int lineWidth, const ENUM_LINE_STYLE lineStyle, string &lastRevision)
{
   string fileName = ResolveSegmentSlotJsonFileName(slotName, jsonFileName);
   if(StringLen(fileName) == 0)
      return false;

   string actualPrefix = BuildSegmentSlotPrefix(prefix, slotName);
   string metaName = ChanBuildMetaObjectName("DrawChanSegments", actualPrefix, slotName);
   string renderFingerprint = BuildSegmentRenderFingerprint(fileName, actualPrefix, lineColor, lineWidth, lineStyle);

   string cachedFingerprint = "";
   string cachedRevision = "";
   int cachedObjectCount = 0;
   bool hasMeta = ChanTryReadSlotMeta(metaName, cachedFingerprint, cachedRevision, cachedObjectCount);
   if(hasMeta && cachedFingerprint == renderFingerprint)
   {
      string revisionProbe = "";
      if(ChanReadFilePrefix(fileName, RevisionProbeBytes, revisionProbe))
      {
         string probeRevision = ChanGetJsonValue(revisionProbe, "revision");
         if(probeRevision != "" && probeRevision == cachedRevision)
         {
            if(TrustCachedObjectsOnSwitch || ChanSlotObjectsExist(actualPrefix, cachedObjectCount))
            {
               lastRevision = probeRevision;
               return false;
            }
         }
      }
   }

   string json = "";
   if(!ChanReadFileText(fileName, json))
   {
      PrintFormat("[%s] cannot open JSON file: %s (put it under MQL5/Files)", slotName, fileName);
      return false;
   }
   json = ChanTrim(json);
   if(StringLen(json) == 0)
   {
      PrintFormat("[%s] empty JSON file: %s", slotName, fileName);
      return false;
   }

   string revision = ChanGetJsonValue(json, "revision");
   if(revision != "")
   {
      if(hasMeta && cachedFingerprint == renderFingerprint && cachedRevision == revision)
      {
         if(TrustCachedObjectsOnSwitch || ChanSlotObjectsExist(actualPrefix, cachedObjectCount))
         {
            lastRevision = revision;
            return false;
         }
      }
   }

   int segPos = FindSegmentArrayPosition(json);
   if(segPos < 0)
   {
      PrintFormat("[%s] JSON has no segments field: %s", slotName, fileName);
      return false;
   }
   int bpos = StringFind(json, "[", segPos);
   // Segment objects are flat; using the first array close mirrors DrawChanLinesv1
   // and avoids a full bracket-matching scan over MB-scale JSON on MT5 load.
   int epos = StringFind(json, "]", bpos);
   if(bpos < 0 || epos < 0)
   {
      PrintFormat("[%s] invalid segments array: %s", slotName, fileName);
      return false;
   }
   string inner = StringSubstr(json, bpos + 1, epos - bpos - 1);

   int p = 0;
   int rendered = 0;
   int updated = 0;
   int skipped = 0;
   while(true)
   {
      int ostart = StringFind(inner, "{", p);
      if(ostart < 0) break;
      // Segment objects are flat; simple object close is much faster than recursive matching.
      int oend = StringFind(inner, "}", ostart);
      if(oend < 0) break;
      string obj = StringSubstr(inner, ostart + 1, oend - ostart - 1);
      p = oend + 1;

      datetime dt1 = ChanParseDateTime(ChanGetJsonValue(obj, "t1"));
      datetime dt2 = ChanParseDateTime(ChanGetJsonValue(obj, "t2"));
      if(dt1 == 0 || dt2 == 0)
         continue;

      double p1 = StringToDouble(ChanGetJsonValue(obj, "p1"));
      double p2 = StringToDouble(ChanGetJsonValue(obj, "p2"));
      bool isSure = ChanJsonBoolValue(obj, "is_sure", true);
      ENUM_LINE_STYLE resolvedStyle = isSure ? lineStyle : IncompleteLineStyle;
      int resolvedWidth = isSure ? lineWidth : MathMax(1, IncompleteLineWidth);
      string objName = actualPrefix + IntegerToString(rendered);

      if(ObjectFind(0, objName) >= 0)
      {
         bool coordsMatch = (ChanGetObjectPointTime(objName, 0) == dt1
                             && ChanGetObjectPointTime(objName, 1) == dt2
                             && ChanSamePrice(ChanGetObjectPointPrice(objName, 0), p1)
                             && ChanSamePrice(ChanGetObjectPointPrice(objName, 1), p2));
         if(!coordsMatch)
         {
            ChanSetObjectPoint(objName, 0, dt1, p1);
            ChanSetObjectPoint(objName, 1, dt2, p2);
            updated++;
         }
         int curColor = (int)ObjectGetInteger(0, objName, OBJPROP_COLOR);
         int curWidth = (int)ObjectGetInteger(0, objName, OBJPROP_WIDTH);
         int curStyle = (int)ObjectGetInteger(0, objName, OBJPROP_STYLE);
         if(curColor != (int)lineColor) ObjectSetInteger(0, objName, OBJPROP_COLOR, lineColor);
         if(curWidth != resolvedWidth) ObjectSetInteger(0, objName, OBJPROP_WIDTH, resolvedWidth);
         if(curStyle != (int)resolvedStyle) ObjectSetInteger(0, objName, OBJPROP_STYLE, resolvedStyle);
         if(coordsMatch && curColor == (int)lineColor && curWidth == resolvedWidth && curStyle == (int)resolvedStyle)
            skipped++;
      }
      else
      {
         if(!ObjectCreate(0, objName, OBJ_TREND, 0, dt1, p1, dt2, p2))
         {
            PrintFormat("[%s] failed to create object: %s err=%d", slotName, objName, GetLastError());
            continue;
         }
         ObjectSetInteger(0, objName, OBJPROP_COLOR, lineColor);
         ObjectSetInteger(0, objName, OBJPROP_WIDTH, resolvedWidth);
         ObjectSetInteger(0, objName, OBJPROP_STYLE, resolvedStyle);
         ObjectSetInteger(0, objName, OBJPROP_RAY_RIGHT, false);
         ObjectSetInteger(0, objName, OBJPROP_SELECTABLE, false);
         ObjectSetInteger(0, objName, OBJPROP_HIDDEN, false);
      }
      rendered++;
   }

   for(int i = rendered; ; i++)
   {
      string staleName = actualPrefix + IntegerToString(i);
      if(ObjectFind(0, staleName) < 0) break;
      ObjectDelete(0, staleName);
   }

   if(revision != "") lastRevision = revision;
   ChanWriteSlotMeta(metaName, renderFingerprint, revision, rendered);
   PrintFormat("[%s] segments rendered: total=%d updated=%d skipped=%d file=%s", slotName, rendered, updated, skipped, fileName);
   return true;
}

bool DrawAllSegments()
{
   // Batch object changes like DrawChanLinesv1: thousands of ObjectCreate/ObjectDelete
   // calls otherwise fire chart object events and can freeze the terminal.
   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, false);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, false);

   bool changed = false;
   changed = DrawSegmentsFromJsonSlot("L0", JsonFileName1, Prefix1, DefaultColor1, LineWidth1, LineStyle1, g_lastRevision1) || changed;
   changed = DrawSegmentsFromJsonSlot("L1", JsonFileName2, Prefix2, DefaultColor2, LineWidth2, LineStyle2, g_lastRevision2) || changed;
   changed = DrawSegmentsFromJsonSlot("L2", JsonFileName3, Prefix3, DefaultColor3, LineWidth3, LineStyle3, g_lastRevision3) || changed;

   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true);

   if(changed)
      ChartRedraw();
   return changed;
}

void DrawNextStage()
{
   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, false);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, false);

   bool changed = false;
   if(g_drawStage == 0)
      changed = DrawSegmentsFromJsonSlot("L0", JsonFileName1, Prefix1, DefaultColor1, LineWidth1, LineStyle1, g_lastRevision1);
   else if(g_drawStage == 1)
      changed = DrawSegmentsFromJsonSlot("L1", JsonFileName2, Prefix2, DefaultColor2, LineWidth2, LineStyle2, g_lastRevision2);
   else if(g_drawStage == 2)
      changed = DrawSegmentsFromJsonSlot("L2", JsonFileName3, Prefix3, DefaultColor3, LineWidth3, LineStyle3, g_lastRevision3);

   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true);
   if(changed)
      ChartRedraw();

   g_drawStage++;
   if(g_drawStage >= 3)
   {
      EventKillTimer();
      if(RefreshSeconds > 0)
         EventSetTimer(RefreshSeconds);
   }
}

int OnInit()
{
   g_drawStage = 0;
   EventSetMillisecondTimer(50);
   return INIT_SUCCEEDED;
}

int OnCalculate(const int rates_total, const int prev_calculated, const datetime &time[], const double &open[], const double &high[], const double &low[], const double &close[], const long &tick_volume[], const long &volume[], const int &spread[])
{
   // Heavy JSON parsing and object updates are timer-driven. Running them on
   // every calculation/tick makes chart loading and scrolling unnecessarily slow.
   return rates_total;
}

void OnTimer()
{
   if(g_drawStage >= 3)
   {
      g_drawStage = 0;
      EventKillTimer();
      EventSetMillisecondTimer(50);
   }
   DrawNextStage();
}

void OnDeinit(const int reason)
{
   EventKillTimer();
}
