//+------------------------------------------------------------------+
//| DrawChanCentersOnly_v1.mq5                                       |
//| Draws Chan L1/L2 centers only from flat MT5 centers JSON files.   |
//+------------------------------------------------------------------+
#property strict
#property indicator_chart_window
#property indicator_plots 0

#include "ChanMt5Common.mqh"

input bool     ShowL1Centers          = true;
input string   L1CenterJsonFileName   = "{SYMBOL}_KL_TYPE_K_1M_L1_centers.json";
input string   L1CenterPrefix         = "l1center_";
input color    L1CenterColor          = clrDodgerBlue;
input int      L1CenterBorderWidth    = 1;
input ENUM_LINE_STYLE L1CenterLineStyle = STYLE_DOT;
input bool     L1CenterFill           = false;
input int      L1CenterDisplayCount   = 0;
input bool     ShowL1CenterLabels     = true;
input int      L1CenterLabelFontSize  = 8;

input bool     ShowL2Centers          = true;
input string   L2CenterJsonFileName   = "{SYMBOL}_KL_TYPE_K_1M_L2_centers.json";
input string   L2CenterPrefix         = "l2center_";
input color    L2CenterColor          = clrOrange;
input int      L2CenterBorderWidth    = 2;
input ENUM_LINE_STYLE L2CenterLineStyle = STYLE_DASH;
input bool     L2CenterFill           = false;
input int      L2CenterDisplayCount   = 0;
input bool     ShowL2CenterLabels     = true;
input int      L2CenterLabelFontSize  = 9;

input int      RefreshSeconds         = 1800;
input bool     TrustCachedObjectsOnSwitch = true;
input int      RevisionProbeBytes     = 2048;

int g_drawStage = 0;

string BuildCenterSlotPrefix(string basePrefix, string slotName)
{
   string prefix = ChanTrim(basePrefix);
   if(StringLen(prefix) == 0)
      prefix = slotName + "center_";
   return ChanSafeFileToken(_Symbol) + "_" + ChanResolveLevelToken() + "_" + prefix + slotName + "_";
}

string BuildCenterFingerprint(string fileName, string prefix, color borderColor, int borderWidth, ENUM_LINE_STYLE lineStyle, bool fill, bool showLabels, int labelFontSize, int displayCount)
{
   return fileName + "|" + prefix + "|" + IntegerToString((int)borderColor) + "|"
      + IntegerToString(borderWidth) + "|" + IntegerToString((int)lineStyle) + "|"
      + (fill ? "1" : "0") + "|" + (showLabels ? "1" : "0") + "|"
      + IntegerToString(labelFontSize) + "|" + IntegerToString(displayCount);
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

void UpsertCenterRect(string name, datetime startTime, datetime endTime, double zd, double zg, color borderColor, int borderWidth, ENUM_LINE_STYLE lineStyle, bool fill)
{
   if(ObjectFind(0, name) < 0)
   {
      if(!ObjectCreate(0, name, OBJ_RECTANGLE, 0, startTime, zg, endTime, zd))
      {
         PrintFormat("failed to create center rectangle: %s err=%d", name, GetLastError());
         return;
      }
   }
   else
   {
      ObjectSetInteger(0, name, OBJPROP_TIME, 0, startTime);
      ObjectSetDouble(0, name, OBJPROP_PRICE, 0, zg);
      ObjectSetInteger(0, name, OBJPROP_TIME, 1, endTime);
      ObjectSetDouble(0, name, OBJPROP_PRICE, 1, zd);
   }
   ObjectSetInteger(0, name, OBJPROP_COLOR, borderColor);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, borderWidth);
   ObjectSetInteger(0, name, OBJPROP_STYLE, lineStyle);
   ObjectSetInteger(0, name, OBJPROP_FILL, fill);
   ObjectSetInteger(0, name, OBJPROP_BACK, true);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, false);
}

void UpsertCenterLabel(string name, string text, datetime labelTime, double labelPrice, color labelColor, int fontSize)
{
   if(ObjectFind(0, name) < 0)
   {
      if(!ObjectCreate(0, name, OBJ_TEXT, 0, labelTime, labelPrice))
      {
         PrintFormat("failed to create center label: %s err=%d", name, GetLastError());
         return;
      }
      ObjectSetString(0, name, OBJPROP_FONT, "Arial");
   }
   else
   {
      ObjectSetInteger(0, name, OBJPROP_TIME, 0, labelTime);
      ObjectSetDouble(0, name, OBJPROP_PRICE, 0, labelPrice);
   }
   ObjectSetString(0, name, OBJPROP_TEXT, text);
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, fontSize);
   ObjectSetInteger(0, name, OBJPROP_COLOR, labelColor);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, false);
}

int DrawCenterObjectsFromArray(string inner, string actualPrefix, string slotName, color borderColor, int borderWidth, ENUM_LINE_STYLE lineStyle, bool fill, int displayCount, bool showLabels, int labelFontSize)
{
   int p = 0;
   int parsed = 0;
   int rendered = 0;
   while(displayCount <= 0 || parsed < displayCount)
   {
      int ostart = StringFind(inner, "{", p);
      if(ostart < 0) break;
      int oend = ChanFindMatchingJsonChar(inner, ostart, 123, 125);
      if(oend < 0) break;
      string obj = StringSubstr(inner, ostart + 1, oend - ostart - 1);
      p = oend + 1;
      parsed++;

      datetime startTime = ChanParseDateTime(ChanGetJsonValue(obj, "start_time"));
      datetime endTime = ChanParseDateTime(ChanGetJsonValue(obj, "end_time"));
      double zd = StringToDouble(ChanGetJsonValue(obj, "zd"));
      double zg = StringToDouble(ChanGetJsonValue(obj, "zg"));
      if(startTime == 0 || endTime == 0 || zd == 0.0 || zg == 0.0 || endTime <= startTime)
         continue;
      if(zg < zd)
      {
         double tmp = zg;
         zg = zd;
         zd = tmp;
      }

      string rectName = actualPrefix + "rect_" + IntegerToString(rendered);
      UpsertCenterRect(rectName, startTime, endTime, zd, zg, borderColor, borderWidth, lineStyle, fill);

      if(showLabels)
      {
         string centerIdx = ChanGetJsonValue(obj, "center_idx");
         string parentName = ChanGetJsonValue(obj, "parent_name");
         if(StringLen(parentName) == 0)
            parentName = ChanGetJsonValue(obj, "parent_l2_name");
         string lifecycleState = ChanGetJsonValue(obj, "lifecycle_state");
         string labelText = slotName + " center";
         if(StringLen(centerIdx) > 0) labelText += " " + centerIdx;
         if(StringLen(parentName) > 0) labelText += " / " + parentName;
         if(lifecycleState == "LIVE_TAIL_OPEN") labelText += " [LIVE/REPAINT]";
         else if(lifecycleState == "LEFT_INSIDE_PARENT") labelText += " [LEFT]";
         else if(lifecycleState == "PARENT_BOUNDARY_NO_LEAVE") labelText += " [PARENT END]";
         datetime labelTime = startTime + (endTime - startTime) / 2;
         string labelName = actualPrefix + "label_" + IntegerToString(rendered);
         UpsertCenterLabel(labelName, labelText, labelTime, zg, borderColor, labelFontSize);
      }
      rendered++;
   }
   DeleteStaleCenterObjects(actualPrefix, rendered, showLabels);
   return rendered;
}

bool DrawCenterSlot(string slotName, bool enabled, string templateFileName, string basePrefix, color borderColor, int borderWidth, ENUM_LINE_STYLE lineStyle, bool fill, int displayCount, bool showLabels, int labelFontSize)
{
   string actualPrefix = BuildCenterSlotPrefix(basePrefix, slotName);
   if(!enabled)
   {
      ChanDeleteObjectsByPrefix(actualPrefix);
      return false;
   }

   string fileName = ChanResolveFallbackJsonFileName(ChanResolveTemplateFileName(templateFileName));
   string metaName = ChanBuildMetaObjectName("DrawChanCentersOnly_v1", actualPrefix, slotName);
   string fingerprint = BuildCenterFingerprint(fileName, actualPrefix, borderColor, borderWidth, lineStyle, fill, showLabels, labelFontSize, displayCount);
   string cachedFingerprint = "";
   string cachedRevision = "";
   int cachedObjectCount = 0;
   bool hasMeta = ChanTryReadSlotMeta(metaName, cachedFingerprint, cachedRevision, cachedObjectCount);
   if(hasMeta && cachedFingerprint == fingerprint)
   {
      string revisionProbe = "";
      if(ChanReadFilePrefix(fileName, RevisionProbeBytes, revisionProbe))
      {
         string probeRevision = ChanGetJsonValue(revisionProbe, "revision");
         if(probeRevision != "" && probeRevision == cachedRevision)
         {
            if(TrustCachedObjectsOnSwitch || ChanSlotObjectsExist(actualPrefix, cachedObjectCount, "rect_"))
               return false;
         }
      }
   }

   string json = "";
   if(!ChanReadFileText(fileName, json))
   {
      PrintFormat("[%s centers] cannot open JSON file: %s", slotName, fileName);
      return false;
   }
   json = ChanTrim(json);
   if(StringLen(json) == 0)
   {
      PrintFormat("[%s centers] empty JSON file: %s", slotName, fileName);
      return false;
   }

   string revision = ChanGetJsonValue(json, "revision");
   if(revision != "")
   {
      if(hasMeta && cachedFingerprint == fingerprint && cachedRevision == revision)
      {
         if(TrustCachedObjectsOnSwitch || ChanSlotObjectsExist(actualPrefix, cachedObjectCount, "rect_"))
            return false;
      }
   }

   string inner = ChanExtractJsonArrayByKey(json, "centers");
   if(StringLen(inner) == 0)
   {
      PrintFormat("[%s centers] JSON has no top-level centers[]: %s", slotName, fileName);
      ChanDeleteObjectsByPrefix(actualPrefix);
      ChanWriteSlotMeta(metaName, fingerprint, revision, 0);
      return false;
   }

   int rendered = DrawCenterObjectsFromArray(inner, actualPrefix, slotName, borderColor, borderWidth, lineStyle, fill, displayCount, showLabels, labelFontSize);
   ChanWriteSlotMeta(metaName, fingerprint, revision, rendered);
   PrintFormat("[%s centers] rendered: total=%d file=%s", slotName, rendered, fileName);
   return true;
}

bool DrawAllCenters()
{
   bool changed = false;
   changed = DrawCenterSlot("L1", ShowL1Centers, L1CenterJsonFileName, L1CenterPrefix, L1CenterColor, L1CenterBorderWidth, L1CenterLineStyle, L1CenterFill, L1CenterDisplayCount, ShowL1CenterLabels, L1CenterLabelFontSize) || changed;
   changed = DrawCenterSlot("L2", ShowL2Centers, L2CenterJsonFileName, L2CenterPrefix, L2CenterColor, L2CenterBorderWidth, L2CenterLineStyle, L2CenterFill, L2CenterDisplayCount, ShowL2CenterLabels, L2CenterLabelFontSize) || changed;
   return changed;
}

void DrawNextCenterStage()
{
   bool changed = false;
   if(g_drawStage == 0)
      changed = DrawCenterSlot("L1", ShowL1Centers, L1CenterJsonFileName, L1CenterPrefix, L1CenterColor, L1CenterBorderWidth, L1CenterLineStyle, L1CenterFill, L1CenterDisplayCount, ShowL1CenterLabels, L1CenterLabelFontSize);
   else if(g_drawStage == 1)
      changed = DrawCenterSlot("L2", ShowL2Centers, L2CenterJsonFileName, L2CenterPrefix, L2CenterColor, L2CenterBorderWidth, L2CenterLineStyle, L2CenterFill, L2CenterDisplayCount, ShowL2CenterLabels, L2CenterLabelFontSize);

   if(changed)
      ChartRedraw();

   g_drawStage++;
   if(g_drawStage >= 2)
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
   if(g_drawStage >= 2)
   {
      g_drawStage = 0;
      EventKillTimer();
      EventSetMillisecondTimer(50);
   }
   DrawNextCenterStage();
}

void OnDeinit(const int reason)
{
   EventKillTimer();
}
