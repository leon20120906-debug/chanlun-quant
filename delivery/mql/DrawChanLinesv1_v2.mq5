//+------------------------------------------------------------------+
//| DrawChanLinesv1.mq5                                               |
//+------------------------------------------------------------------+
#property strict
#property indicator_chart_window
#property indicator_plots 0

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

const bool   ShowBspSignals        = false; // hard-retired; old BSP reader cannot be enabled
input string BspFlowFileName       = "{SYMBOL}_KL_TYPE_K_1M_bsp_flow.json";
input string BspPrefix             = "bsp_";
input int    BspDisplayCaseCount   = 5;
input bool   ShowBspEnterSignals   = true;
input bool   ShowBspPrepareSignals = true;
input bool   ShowBspWaitSignals    = false;
input color  BspBuyColor           = clrRed;
input color  BspSellColor          = clrLime;
input color  BspPrepareColor       = clrDeepSkyBlue;
input int    BspArrowSize          = 2;
input int    BspTextFontSize       = 8;
input int    BspArrowOffsetPoints  = 80;
input int    BspTextOffsetPoints   = 140;

input bool   UseFullHistoryL0L1 = false;
input int    RefreshSeconds = 30;
// Fast period switching: when revision/fingerprint meta matches, trust existing
// chart objects instead of reading full MB-scale JSON and ObjectFind-ing every line.
input bool   TrustCachedObjectsOnSwitch = true;
input int    RevisionProbeBytes = 2048;
input int    QuickTailSegmentCount = 32;
input int    QuickTailReadBytes = 65536;
// 0 disables periodic full reconciliation. Initial load remains full.
input int    FullReconcileSeconds = 0;

// Source selection is appended after the legacy inputs so existing chart
// templates keep their old input positions. PROFILE_NONE means AUTO.
enum ENUM_CHAN_SOURCE_PROFILE
{
   PROFILE_NONE    = 0,
   VER7_CANONICAL  = 1,
   VER6_SIDEPATH   = 2,
   VER6_LEGACY     = 3
};

enum ENUM_SOURCE_PROBE_STATUS
{
   SOURCE_PROBE_INVALID = 0,
   SOURCE_PROBE_PENDING = 1,
   SOURCE_PROBE_VALID   = 2
};

enum ENUM_DRAW_RESULT
{
   DRAW_FAILED    = 0,
   DRAW_UNCHANGED = 1,
   DRAW_UPDATED   = 2
};

input ENUM_CHAN_SOURCE_PROFILE SourceMode = PROFILE_NONE;
input string JsonFileName4 = "{SYMBOL}_KL_TYPE_K_1M_L3.json";
input string Prefix4       = "seg_l3_";
input color  DefaultColor4 = clrOrange;
input int    LineWidth4    = 4;
input ENUM_LINE_STYLE LineStyle4 = STYLE_SOLID;
input string JsonFileName5 = "{SYMBOL}_KL_TYPE_K_1M_L4.json";
input string Prefix5       = "seg_l4_";
input color  DefaultColor5 = clrMagenta;
input int    LineWidth5    = 5;
input ENUM_LINE_STYLE LineStyle5 = STYLE_SOLID;
input string SidepathJsonFileName1 = "{SYMBOL}_KL_TYPE_K_1M_L0_sidepath_mt5.json";
input string SidepathJsonFileName2 = "{SYMBOL}_KL_TYPE_K_1M_L1_sidepath_mt5.json";
input string SidepathJsonFileName3 = "{SYMBOL}_KL_TYPE_K_1M_L2_sidepath_mt5.json";
input string SidepathJsonFileName4 = "{SYMBOL}_KL_TYPE_K_1M_L3_sidepath_mt5.json";
input string SidepathJsonFileName5 = "{SYMBOL}_KL_TYPE_K_1M_L4_sidepath_mt5.json";
input string GenerationFileName = "{SYMBOL}_KL_TYPE_K_1M_generation.json";
input string SidepathGenerationFileName = "{SYMBOL}_KL_TYPE_K_1M_sidepath_generation.json";
string g_lastRevision1 = "";
string g_lastRevision2 = "";
string g_lastRevision3 = "";
string g_lastRevision4 = "";
string g_lastRevision5 = "";
string g_lastBspSignature = "";
datetime g_lastFullReconcile1 = 0;
datetime g_lastFullReconcile2 = 0;
datetime g_lastFullReconcile3 = 0;
datetime g_lastFullReconcile4 = 0;
datetime g_lastFullReconcile5 = 0;
int g_drawStage = 0;
ENUM_CHAN_SOURCE_PROFILE g_activeProfile = PROFILE_NONE;
ENUM_CHAN_SOURCE_PROFILE g_committedProfile = PROFILE_NONE;
ENUM_CHAN_SOURCE_PROFILE g_selectedProfile = PROFILE_NONE;
ENUM_SOURCE_PROBE_STATUS g_selectedProbeStatus = SOURCE_PROBE_INVALID;
datetime g_selectedFreshness = 0;
string g_selectedRevisionSignature = "";
string g_cycleGenerationRevision = "";
string g_expectedRevision1 = "";
string g_expectedRevision2 = "";
string g_expectedRevision3 = "";
string g_expectedRevision4 = "";
string g_expectedRevision5 = "";
string g_cycleLegacyRevision1 = "";
string g_cycleLegacyRevision2 = "";
string g_cycleLegacyRevision3 = "";
string g_legacyProbeSignature = "";
int g_legacyProbeStableSamples = 0;
uint g_legacyProbeTick = 0;
datetime g_lastSourceWarning = 0;
datetime g_lastGenerationWarning = 0;
bool g_cycleSnapshotActive = false;
ENUM_CHAN_SOURCE_PROFILE g_cycleSnapshotProfile = PROFILE_NONE;
string g_cycleSnapshotJson1 = "";
string g_cycleSnapshotJson2 = "";
string g_cycleSnapshotJson3 = "";
string g_cycleSnapshotJson4 = "";
string g_cycleSnapshotJson5 = "";
string g_cycleSnapshotRevision1 = "";
string g_cycleSnapshotRevision2 = "";
string g_cycleSnapshotRevision3 = "";
string g_cycleSnapshotRevision4 = "";
string g_cycleSnapshotRevision5 = "";
bool g_cycleBackupActive = false;
bool g_cycleTransactionStarted = false;
ENUM_CHAN_SOURCE_PROFILE g_backupProfile = PROFILE_NONE;
bool g_backupSnapshotActive = false;
ENUM_CHAN_SOURCE_PROFILE g_backupSnapshotProfile = PROFILE_NONE;
string g_backupSnapshotJson1 = "";
string g_backupSnapshotJson2 = "";
string g_backupSnapshotJson3 = "";
string g_backupSnapshotJson4 = "";
string g_backupSnapshotJson5 = "";
string g_backupSnapshotRevision1 = "";
string g_backupSnapshotRevision2 = "";
string g_backupSnapshotRevision3 = "";
string g_backupSnapshotRevision4 = "";
string g_backupSnapshotRevision5 = "";
string g_backupGenerationRevision = "";
string g_backupExpectedRevision1 = "";
string g_backupExpectedRevision2 = "";
string g_backupExpectedRevision3 = "";
string g_backupExpectedRevision4 = "";
string g_backupExpectedRevision5 = "";
string g_backupLastRevision1 = "";
string g_backupLastRevision2 = "";
string g_backupLastRevision3 = "";
string g_backupLastRevision4 = "";
string g_backupLastRevision5 = "";
datetime g_backupLastFullReconcile1 = 0;
datetime g_backupLastFullReconcile2 = 0;
datetime g_backupLastFullReconcile3 = 0;
datetime g_backupLastFullReconcile4 = 0;
datetime g_backupLastFullReconcile5 = 0;
int EffectiveRefreshSeconds()
{
   if(RefreshSeconds <= 0)
      return 0;
   // Existing chart templates may retain the old 1800-second input after an
   // EX5 update. Cap it so deployed instances still pick up new JSON quickly.
   return MathMin(RefreshSeconds, 30);
}

string BuildMetaObjectName(string actualPrefix, string slotName)
{
   return "__DrawChanLinesv1_META__" + slotName + "__" + actualPrefix;
}

string BuildRenderStateFingerprint(
   string fileName,
   string actualPrefix,
   color lineColor,
   int lineWidth,
   ENUM_LINE_STYLE lineStyle)
{
   return fileName + "|"
      + actualPrefix + "|"
      + IntegerToString((int)lineColor) + "|"
      + IntegerToString(lineWidth) + "|"
      + IntegerToString((int)lineStyle) + "|"
      + IntegerToString((int)IncompleteLineStyle) + "|"
      + IntegerToString(IncompleteLineWidth) + "|"
      + "pending_preview_v1";
}

bool TryReadSlotMeta(string metaName, string &fingerprint, string &revision, int &objectCount)
{
   if(ObjectFind(0, metaName) < 0)
      return false;

   string text = ObjectGetString(0, metaName, OBJPROP_TEXT);
   if(StringLen(text) == 0)
      return false;

   string parts[];
   int count = StringSplit(text, '\n', parts);
   if(count < 3)
      return false;

   fingerprint = parts[0];
   revision = parts[1];
   objectCount = (int)StringToInteger(parts[2]);
   return true;
}

void WriteSlotMeta(string metaName, string fingerprint, string revision, int objectCount)
{
   if(ObjectFind(0, metaName) < 0)
   {
      if(!ObjectCreate(0, metaName, OBJ_LABEL, 0, 0, 0))
         return;
      ObjectSetInteger(0, metaName, OBJPROP_CORNER, CORNER_LEFT_UPPER);
      ObjectSetInteger(0, metaName, OBJPROP_XDISTANCE, 0);
      ObjectSetInteger(0, metaName, OBJPROP_YDISTANCE, 0);
   }

   ObjectSetString(0, metaName, OBJPROP_TEXT, fingerprint + "\n" + revision + "\n" + IntegerToString(objectCount));
   ObjectSetInteger(0, metaName, OBJPROP_HIDDEN, true);
   ObjectSetInteger(0, metaName, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, metaName, OBJPROP_SELECTED, false);
   ObjectSetInteger(0, metaName, OBJPROP_COLOR, clrNONE);
}

bool SlotObjectsExist(string actualPrefix, int expectedCount)
{
   if(expectedCount <= 0)
      return true;

   for(int i = 0; i < expectedCount; i++)
   {
      string objName = actualPrefix + IntegerToString(i);
      if(ObjectFind(0, objName) < 0)
         return false;
   }

   return true;
}

// ---------- 工具函数 ----------
string Trim(string s)
{
   int start = 0;
   int end   = StringLen(s) - 1;
   while(start <= end && StringGetCharacter(s, start) <= 32) start++;
   while(end >= start && StringGetCharacter(s, end) <= 32) end--;
   if(start > end) return("");
   return StringSubstr(s, start, end - start + 1);
}

string NormalizeJsonText(string text)
{
   string clean = "";
   for(int i = 0; i < StringLen(text); i++)
   {
      int ch = StringGetCharacter(text, i);
      if(ch >= 32)
         clean += StringSubstr(text, i, 1);
   }
   return clean;
}

bool ReadJsonFileText(string fileName, string &json)
{
   json = "";

   int handle = FileOpen(fileName, FILE_READ | FILE_BIN | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE, 0, CP_UTF8);
   if(handle != INVALID_HANDLE)
   {
      int fileSize = (int)FileSize(handle);
      if(fileSize > 0)
      {
         if(IsStopped())
         {
            FileClose(handle);
            return false;
         }

         ulong positionBefore = FileTell(handle);
         ResetLastError();
         json = FileReadString(handle, fileSize);
         int readError = GetLastError();
         ulong positionAfter = FileTell(handle);
         bool readComplete = !IsStopped()
            && readError == 0
            && positionAfter >= positionBefore
            && positionAfter - positionBefore >= (ulong)fileSize;
         FileClose(handle);
         if(!readComplete)
         {
            json = "";
            return false;
         }
      }
      else
         FileClose(handle);

      if(StringFind(json, "\"segments\"") >= 0
         || StringFind(json, "\"final_segments\"") >= 0
         || StringFind(json, "\"final_l1_segments\"") >= 0
         || StringFind(json, "\"final_l2_segments\"") >= 0
         || StringFind(json, "\"recent_cases\"") >= 0
         || StringFind(json, "\"selected_case\"") >= 0)
         return true;
   }

   // Fallback for broker terminals/builds where binary string reads are
   // incomplete or where the JSON was written as text records. This is slower
   // than the binary fast path, but it preserves the original working behavior.
   handle = FileOpen(fileName, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE, 0, CP_UTF8);
   if(handle == INVALID_HANDLE)
      return false;

   json = "";
   while(!FileIsEnding(handle))
   {
      if(IsStopped())
      {
         FileClose(handle);
         json = "";
         return false;
      }

      ulong positionBefore = FileTell(handle);
      ResetLastError();
      string chunk = FileReadString(handle);
      int readError = GetLastError();
      ulong positionAfter = FileTell(handle);
      if(IsStopped() || readError != 0 || positionAfter <= positionBefore)
      {
         FileClose(handle);
         json = "";
         return false;
      }
      json += chunk;
   }

   FileClose(handle);
   return StringLen(json) > 0;
}


bool ReadJsonFilePrefix(string fileName, int maxBytes, string &jsonPrefix)
{
   jsonPrefix = "";
   int bytesToRead = MathMax(256, maxBytes);

   int handle = FileOpen(fileName, FILE_READ | FILE_BIN | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE, 0, CP_UTF8);
   if(handle != INVALID_HANDLE)
   {
      int fileSize = (int)FileSize(handle);
      if(fileSize > 0)
      {
         int count = MathMin(fileSize, bytesToRead);
         if(IsStopped())
         {
            FileClose(handle);
            return false;
         }

         ulong positionBefore = FileTell(handle);
         ResetLastError();
         jsonPrefix = FileReadString(handle, count);
         int readError = GetLastError();
         ulong positionAfter = FileTell(handle);
         bool readComplete = !IsStopped()
            && readError == 0
            && positionAfter >= positionBefore
            && positionAfter - positionBefore >= (ulong)count;
         FileClose(handle);
         if(!readComplete)
         {
            jsonPrefix = "";
            return false;
         }
      }
      else
         FileClose(handle);
      if(StringFind(jsonPrefix, "\"revision\"") >= 0)
         return true;
   }

   handle = FileOpen(fileName, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE, 0, CP_UTF8);
   if(handle == INVALID_HANDLE)
      return false;

   jsonPrefix = "";
   while(!FileIsEnding(handle) && StringLen(jsonPrefix) < bytesToRead)
   {
      if(IsStopped())
      {
         FileClose(handle);
         jsonPrefix = "";
         return false;
      }

      ulong positionBefore = FileTell(handle);
      ResetLastError();
      string chunk = FileReadString(handle);
      int readError = GetLastError();
      ulong positionAfter = FileTell(handle);
      if(IsStopped() || readError != 0 || positionAfter <= positionBefore)
      {
         FileClose(handle);
         jsonPrefix = "";
         return false;
      }
      jsonPrefix += chunk;
   }
   FileClose(handle);
   return StringLen(jsonPrefix) > 0;
}

bool ReadJsonFileTail(string fileName, int maxBytes, string &jsonTail)
{
   jsonTail = "";
   int bytesToRead = MathMax(4096, maxBytes);
   int handle = FileOpen(fileName, FILE_READ | FILE_BIN | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE, 0, CP_UTF8);
   if(handle == INVALID_HANDLE)
      return false;

   int fileSize = (int)FileSize(handle);
   if(fileSize > 0)
   {
      int count = MathMin(fileSize, bytesToRead);
      if(IsStopped() || !FileSeek(handle, fileSize - count, SEEK_SET))
      {
         FileClose(handle);
         return false;
      }

      ulong positionBefore = FileTell(handle);
      ResetLastError();
      jsonTail = FileReadString(handle, count);
      int readError = GetLastError();
      ulong positionAfter = FileTell(handle);
      bool readComplete = !IsStopped()
         && readError == 0
         && positionAfter >= positionBefore
         && positionAfter - positionBefore >= (ulong)count;
      FileClose(handle);
      if(!readComplete)
      {
         jsonTail = "";
         return false;
      }
   }
   else
      FileClose(handle);
   return StringLen(jsonTail) > 0;
}

int CountCompleteJsonObjects(string text)
{
   int count = 0;
   int p = 0;
   while(true)
   {
      int ostart = StringFind(text, "{", p);
      if(ostart < 0) break;
      int oend = StringFind(text, "}", ostart);
      if(oend < 0) break;
      count++;
      p = oend + 1;
   }
   return count;
}

string GetJsonValue(string obj, string key)
{
   string keypat = "\"" + key + "\"";
   int kpos = StringFind(obj, keypat);
   if(kpos < 0) return("");
   int colon = StringFind(obj, ":", kpos + StringLen(keypat));
   if(colon < 0) return("");
   int i = colon + 1;
   while(i < StringLen(obj))
   {
      int ch = StringGetCharacter(obj, i);
      if(ch != 32 && ch != 9 && ch != 10 && ch != 13) break;
      i++;
   }
   if(i >= StringLen(obj)) return("");

   int ch = StringGetCharacter(obj, i);
   if(ch == 34)
   {
      int endq = StringFind(obj, "\"", i + 1);
      if(endq < 0) return("");
      return StringSubstr(obj, i + 1, endq - (i + 1));
   }

   int comma = StringFind(obj, ",", i);
   int endpos = (comma < 0) ? StringLen(obj) : comma;
   string val = StringSubstr(obj, i, endpos - i);
   return Trim(val);
}

bool JsonBoolValue(string obj, string key, bool defaultValue)
{
   string value = Trim(GetJsonValue(obj, key));
   if(value == "")
      return defaultValue;
   if(value == "true" || value == "1" || value == "True" || value == "TRUE")
      return true;
   if(value == "false" || value == "0" || value == "False" || value == "FALSE")
      return false;
   return defaultValue;
}

int FindMatchingJsonChar(string text, int openPos, int openChar, int closeChar)
{
   int depth = 0;
   bool inString = false;
   bool escaped = false;
   for(int i = openPos; i < StringLen(text); i++)
   {
      int ch = StringGetCharacter(text, i);
      if(inString)
      {
         if(escaped)
         {
            escaped = false;
            continue;
         }
         if(ch == 92)
         {
            escaped = true;
            continue;
         }
         if(ch == 34)
            inString = false;
         continue;
      }

      if(ch == 34)
      {
         inString = true;
         continue;
      }
      if(ch == openChar)
         depth++;
      if(ch == closeChar)
      {
         depth--;
         if(depth == 0)
            return i;
      }
   }
   return -1;
}

string ExtractJsonObjectByKey(string json, string key)
{
   string keypat = "\"" + key + "\"";
   int kpos = StringFind(json, keypat);
   if(kpos < 0)
      return "";
   int openPos = StringFind(json, "{", kpos + StringLen(keypat));
   if(openPos < 0)
      return "";
   int closePos = FindMatchingJsonChar(json, openPos, 123, 125);
   if(closePos < 0)
      return "";
   return StringSubstr(json, openPos + 1, closePos - openPos - 1);
}

string ExtractJsonArrayByKey(string json, string key)
{
   string keypat = "\"" + key + "\"";
   int kpos = StringFind(json, keypat);
   if(kpos < 0)
      return "";
   int openPos = StringFind(json, "[", kpos + StringLen(keypat));
   if(openPos < 0)
      return "";
   int closePos = FindMatchingJsonChar(json, openPos, 91, 93);
   if(closePos < 0)
      return "";
   return StringSubstr(json, openPos + 1, closePos - openPos - 1);
}

int SimpleTextChecksum(string text)
{
   int checksum = 0;
   for(int i = 0; i < StringLen(text); i++)
      checksum = (checksum * 131 + StringGetCharacter(text, i)) & 0x7fffffff;
   return checksum;
}

string BuildSlotPrefix(string basePrefix, string slotName)
{
   string prefix = Trim(basePrefix);
   if(StringLen(prefix) == 0)
      return slotName + "_";
   return prefix + slotName + "_";
}

string SafeFileToken(string s)
{
   string text = Trim(s);
   string chars[] = {" ", "'", "/", "\\", ":", "."};
   for(int i = 0; i < ArraySize(chars); i++)
      StringReplace(text, chars[i], "_");
   return text;
}

string ResolveLevelToken()
{
   ENUM_TIMEFRAMES tf = (ENUM_TIMEFRAMES)Period();
   if(tf == PERIOD_M1)  return "KL_TYPE_K_1M";
   if(tf == PERIOD_M5)  return "KL_TYPE_K_5M";
   if(tf == PERIOD_M15) return "KL_TYPE_K_15M";
   if(tf == PERIOD_M30) return "KL_TYPE_K_30M";
   if(tf == PERIOD_H1)  return "KL_TYPE_K_60M";
   if(tf == PERIOD_H4)  return "KL_TYPE_K_4H";
   if(tf == PERIOD_D1)  return "KL_TYPE_K_DAY";
   return "KL_TYPE_K_1M";
}

string ResolveJsonFileName(string templateText)
{
   string resolved = Trim(templateText);
   string safeSymbol = SafeFileToken(_Symbol);
   string levelToken = ResolveLevelToken();
   StringReplace(resolved, "{SYMBOL}", safeSymbol);
   StringReplace(resolved, "{LEVEL}", levelToken);
   return resolved;
}

string ResolveFallbackJsonFileName(string fileName)
{
   string resolved = Trim(fileName);
   if(FileIsExist(resolved))
      return resolved;

   string alt = resolved;
   if(StringFind(alt, "_combined_full.json") >= 0)
   {
      StringReplace(alt, "_combined_full.json", "_L1_full.json");
      if(FileIsExist(alt))
         return alt;
   }

   alt = resolved;
   if(StringFind(alt, "_L1_full.json") >= 0)
   {
      StringReplace(alt, "_L1_full.json", "_combined_full.json");
      if(FileIsExist(alt))
         return alt;
   }

   if(StringFind(alt, "_combined.json") >= 0)
   {
      StringReplace(alt, "_combined.json", "_L1.json");
      if(FileIsExist(alt))
         return alt;
   }

   alt = resolved;
   if(StringFind(alt, "_L1.json") >= 0)
   {
      StringReplace(alt, "_L1.json", "_combined.json");
      if(FileIsExist(alt))
         return alt;
   }

   return resolved;
}

string ResolveSlotJsonFileName(const string slotName, const string templateText)
{
   string resolved = ResolveJsonFileName(templateText);
   if(!UseFullHistoryL0L1)
      return ResolveFallbackJsonFileName(resolved);

   string alt = resolved;
   if(slotName == "L0")
   {
      if(StringFind(alt, "_L0.json") >= 0)
      {
         StringReplace(alt, "_L0.json", "_L0_full.json");
         return ResolveFallbackJsonFileName(alt);
      }
      return ResolveFallbackJsonFileName(resolved);
   }

   if(slotName == "L1")
   {
      if(StringFind(alt, "_combined.json") >= 0)
      {
         StringReplace(alt, "_combined.json", "_combined_full.json");
         return ResolveFallbackJsonFileName(alt);
      }
      if(StringFind(alt, "_L1.json") >= 0)
      {
         StringReplace(alt, "_L1.json", "_L1_full.json");
         return ResolveFallbackJsonFileName(alt);
      }
      return ResolveFallbackJsonFileName(resolved);
   }

   return ResolveFallbackJsonFileName(resolved);
}

// 将各种格式的时间字符串转换为 datetime

string ResolveBspFlowJsonFileName()
{
   string resolved = ResolveJsonFileName(BspFlowFileName);
   if(FileIsExist(resolved))
      return resolved;

   string alt = resolved;
   string levelToken = ResolveLevelToken();
   if(levelToken != "KL_TYPE_K_1M" && StringFind(alt, levelToken) >= 0)
   {
      StringReplace(alt, levelToken, "KL_TYPE_K_1M");
      if(FileIsExist(alt))
         return alt;
   }

   alt = ResolveSlotJsonFileName("L0", JsonFileName1);
   if(StringFind(alt, "_L0_full.json") >= 0)
   {
      StringReplace(alt, "_L0_full.json", "_bsp_flow.json");
      if(FileIsExist(alt))
         return alt;
   }

   alt = ResolveSlotJsonFileName("L0", JsonFileName1);
   if(StringFind(alt, "_L0.json") >= 0)
   {
      StringReplace(alt, "_L0.json", "_bsp_flow.json");
      if(FileIsExist(alt))
         return alt;
   }

   return resolved;
}

datetime ParseDateTime(string timeStr)
{
   timeStr = Trim(timeStr);
   timeStr = NormalizeJsonText(timeStr);
   StringReplace(timeStr, "T", " ");
   StringReplace(timeStr, "Z", "");
   StringReplace(timeStr, ".", "-");
   StringReplace(timeStr, "/", "-");

   string datePart = "";
   string timePart = "00:00:00";
   int spacePos = StringFind(timeStr, " ");
   if(spacePos >= 0)
   {
      datePart = StringSubstr(timeStr, 0, spacePos);
      timePart = StringSubstr(timeStr, spacePos + 1);
   }
   else
   {
      datePart = timeStr;
   }

   string timeParts[];
   int timePartsCount = StringSplit(timePart, ':', timeParts);
   if(timePartsCount == 2)
      timePart += ":00";

   string dateParts[];
   int datePartsCount = StringSplit(datePart, '-', dateParts);
   if(datePartsCount == 3)
   {
      if(StringLen(dateParts[1]) == 1) dateParts[1] = "0" + dateParts[1];
      if(StringLen(dateParts[2]) == 1) dateParts[2] = "0" + dateParts[2];
      datePart = dateParts[0] + "." + dateParts[1] + "." + dateParts[2];
      string fullTimeStr = datePart + " " + timePart;
      return StringToTime(fullTimeStr);
   }

   return 0;
}

int FindSegmentArrayPosition(string json)
{
   int segPos = StringFind(json, "\"segments\"");
   if(segPos < 0) segPos = StringFind(json, "\"final_segments\"");
   if(segPos < 0) segPos = StringFind(json, "\"final_l1_segments\"");
   if(segPos < 0) segPos = StringFind(json, "\"final_l2_segments\"");
   return segPos;
}

// 删除当前图表上以 prefix 开头的对象
void DeleteOldPrefixedObjects(string prefix)
{
   if(StringLen(prefix) == 0)
      return;

   int total = ObjectsTotal(0);
   for(int i = total - 1; i >= 0; i--)
   {
      string nm = ObjectName(0, i);
      if(StringLen(nm) >= StringLen(prefix) && StringFind(nm, prefix) == 0)
         ObjectDelete(0, nm);
   }
}

bool SamePrice(double left, double right)
{
   return MathAbs(left - right) < _Point * 0.5;
}

datetime GetObjectPointTime(string objName, int pointIndex)
{
   return (datetime)ObjectGetInteger(0, objName, OBJPROP_TIME, pointIndex);
}

double GetObjectPointPrice(string objName, int pointIndex)
{
   return ObjectGetDouble(0, objName, OBJPROP_PRICE, pointIndex);
}

void SetObjectPoint(string objName, int pointIndex, datetime pointTime, double pointPrice)
{
   ObjectSetInteger(0, objName, OBJPROP_TIME, pointIndex, pointTime);
   ObjectSetDouble(0, objName, OBJPROP_PRICE, pointIndex, pointPrice);
}

bool SetObjectPointIfDifferent(string objName, int pointIndex, datetime pointTime, double pointPrice)
{
   datetime currentTime = GetObjectPointTime(objName, pointIndex);
   double currentPrice = GetObjectPointPrice(objName, pointIndex);
   if(currentTime == pointTime && SamePrice(currentPrice, pointPrice))
      return false;

   SetObjectPoint(objName, pointIndex, pointTime, pointPrice);
   return true;
}

bool IsDecimalDigits(string text)
{
   if(StringLen(text) == 0)
      return false;

   for(int i = 0; i < StringLen(text); i++)
   {
      int ch = StringGetCharacter(text, i);
      if(ch < 48 || ch > 57)
         return false;
   }
   return true;
}

int IndexedObjectSuffix(string objName, string head)
{
   if(StringLen(objName) <= StringLen(head))
      return -1;
   if(StringFind(objName, head) != 0)
      return -1;

   string suffix = StringSubstr(objName, StringLen(head));
   if(!IsDecimalDigits(suffix))
      return -1;

   return (int)StringToInteger(suffix);
}

string SourceProfileName(ENUM_CHAN_SOURCE_PROFILE profile)
{
   if(profile == VER7_CANONICAL) return "VER7_CANONICAL";
   if(profile == VER6_SIDEPATH)  return "VER6_SIDEPATH";
   if(profile == VER6_LEGACY)    return "VER6_LEGACY";
   return "NONE";
}

void WarnSourceWait(string message)
{
   datetime now = TimeCurrent();
   if(g_lastSourceWarning == 0 || now - g_lastSourceWarning >= 5)
   {
      PrintFormat("[DRAW_CHAN_SOURCE] SOURCE_WAIT symbol=%s reason=%s", _Symbol, message);
      g_lastSourceWarning = now;
   }
}

string ProfileSlotTemplate(ENUM_CHAN_SOURCE_PROFILE profile, const string slotName)
{
   if(profile == VER6_SIDEPATH)
   {
      if(slotName == "L0") return SidepathJsonFileName1;
      if(slotName == "L1") return SidepathJsonFileName2;
      if(slotName == "L2") return SidepathJsonFileName3;
      if(slotName == "L3") return SidepathJsonFileName4;
      if(slotName == "L4") return SidepathJsonFileName5;
   }

   if(slotName == "L0") return JsonFileName1;
   if(slotName == "L1") return JsonFileName2;
   if(slotName == "L2") return JsonFileName3;
   if(slotName == "L3") return JsonFileName4;
   if(slotName == "L4") return JsonFileName5;
   return "";
}

string ResolveProfileSlotFileName(ENUM_CHAN_SOURCE_PROFILE profile, const string slotName)
{
   string templ = ProfileSlotTemplate(profile, slotName);
   if(StringLen(templ) == 0)
      return "";
   if(profile == VER6_LEGACY)
      return ResolveSlotJsonFileName(slotName, templ);
   return ResolveJsonFileName(templ);
}

string ResolveActiveSlotJsonFileName(const string slotName, const string legacyTemplate)
{
   if(g_activeProfile == VER7_CANONICAL || g_activeProfile == VER6_SIDEPATH)
      return ResolveProfileSlotFileName(g_activeProfile, slotName);
   return ResolveSlotJsonFileName(slotName, legacyTemplate);
}

string ProbeProfileSlotRevision(ENUM_CHAN_SOURCE_PROFILE profile, const string slotName)
{
   string fileName = ResolveProfileSlotFileName(profile, slotName);
   string prefix = "";
   if(StringLen(fileName) == 0 || !ReadJsonFilePrefix(fileName, RevisionProbeBytes, prefix))
      return "";
   return GetJsonValue(prefix, "revision");
}

string ResolveProfileGenerationFileName(ENUM_CHAN_SOURCE_PROFILE profile)
{
   if(profile == VER6_SIDEPATH)
      return ResolveJsonFileName(SidepathGenerationFileName);
   return ResolveJsonFileName(GenerationFileName);
}

ENUM_SOURCE_PROBE_STATUS ProbeGenerationCandidate(
   ENUM_CHAN_SOURCE_PROFILE profile,
   datetime &freshness,
   string &markerRevision)
{
   freshness = 0;
   markerRevision = "";
   if(profile != VER7_CANONICAL && profile != VER6_SIDEPATH)
      return SOURCE_PROBE_INVALID;

   string markerFile = ResolveProfileGenerationFileName(profile);
   string json = "";
   if(StringLen(markerFile) == 0 || !ReadJsonFileText(markerFile, json))
      return SOURCE_PROBE_INVALID;
   if(GetJsonValue(json, "schema_version") != "sidepath_mt5_generation_v1")
      return SOURCE_PROBE_INVALID;

   string revisions = ExtractJsonObjectByKey(json, "segment_level_revisions");
   markerRevision = GetJsonValue(json, "revision");
   if(StringLen(markerRevision) == 0)
      return SOURCE_PROBE_INVALID;

   for(int stage = 0; stage < 5; stage++)
   {
      string slotName = "L" + IntegerToString(stage);
      string expected = GetJsonValue(revisions, slotName);
      string actual = ProbeProfileSlotRevision(profile, slotName);
      if(StringLen(expected) == 0 || StringLen(actual) == 0 || expected != actual)
         return SOURCE_PROBE_INVALID;
   }

   freshness = (datetime)FileGetInteger(markerFile, FILE_MODIFY_DATE);
   if(freshness <= 0)
      return SOURCE_PROBE_INVALID;
   return SOURCE_PROBE_VALID;
}

ENUM_SOURCE_PROBE_STATUS ProbeLegacyCandidate(datetime &freshness, string &signature)
{
   freshness = 0;
   signature = "";
   string rev1 = ProbeProfileSlotRevision(VER6_LEGACY, "L0");
   string rev2 = ProbeProfileSlotRevision(VER6_LEGACY, "L1");
   string rev3 = ProbeProfileSlotRevision(VER6_LEGACY, "L2");
   if(StringLen(rev1) == 0 || StringLen(rev2) == 0 || StringLen(rev3) == 0)
   {
      g_legacyProbeSignature = "";
      g_legacyProbeStableSamples = 0;
      return SOURCE_PROBE_INVALID;
   }

   string file1 = ResolveProfileSlotFileName(VER6_LEGACY, "L0");
   string file2 = ResolveProfileSlotFileName(VER6_LEGACY, "L1");
   string file3 = ResolveProfileSlotFileName(VER6_LEGACY, "L2");
   datetime m1 = (datetime)FileGetInteger(file1, FILE_MODIFY_DATE);
   datetime m2 = (datetime)FileGetInteger(file2, FILE_MODIFY_DATE);
   datetime m3 = (datetime)FileGetInteger(file3, FILE_MODIFY_DATE);
   if(m1 <= 0 || m2 <= 0 || m3 <= 0)
      return SOURCE_PROBE_INVALID;

   signature = rev1 + "|" + rev2 + "|" + rev3;
   uint nowTick = GetTickCount();
   if(signature == g_legacyProbeSignature)
   {
      if(nowTick != g_legacyProbeTick)
         g_legacyProbeStableSamples++;
   }
   else
   {
      g_legacyProbeSignature = signature;
      g_legacyProbeStableSamples = 1;
   }
   g_legacyProbeTick = nowTick;
   freshness = m1;
   if(m2 < freshness) freshness = m2;
   if(m3 < freshness) freshness = m3;
   if(g_legacyProbeStableSamples < 2)
      return SOURCE_PROBE_PENDING;
   return SOURCE_PROBE_VALID;
}

ENUM_SOURCE_PROBE_STATUS ProbeDataSourceCandidate(
   ENUM_CHAN_SOURCE_PROFILE profile,
   datetime &freshness,
   string &revision)
{
   if(profile == VER6_LEGACY)
      return ProbeLegacyCandidate(freshness, revision);
   return ProbeGenerationCandidate(profile, freshness, revision);
}

void ClearLineSlot(const string slotName, const string basePrefix)
{
   string actualPrefix = BuildSlotPrefix(basePrefix, slotName);
   DeleteOldPrefixedObjects(actualPrefix);
   string metaName = BuildMetaObjectName(actualPrefix, slotName);
   if(ObjectFind(0, metaName) >= 0)
      ObjectDelete(0, metaName);
}

void ResetLineRenderState()
{
   g_lastRevision1 = "";
   g_lastRevision2 = "";
   g_lastRevision3 = "";
   g_lastRevision4 = "";
   g_lastRevision5 = "";
   g_lastFullReconcile1 = 0;
   g_lastFullReconcile2 = 0;
   g_lastFullReconcile3 = 0;
   g_lastFullReconcile4 = 0;
   g_lastFullReconcile5 = 0;
}

void ClearAllLineObjects()
{
   ClearLineSlot("L0", Prefix1);
   ClearLineSlot("L1", Prefix2);
   ClearLineSlot("L2", Prefix3);
   ClearLineSlot("L3", Prefix4);
   ClearLineSlot("L4", Prefix5);
   ResetLineRenderState();
}

void SaveCommittedCycle()
{
   if(g_cycleBackupActive)
      return;
   g_cycleBackupActive = true;
   g_backupProfile = g_committedProfile;
   g_backupSnapshotActive = g_cycleSnapshotActive;
   g_backupSnapshotProfile = g_cycleSnapshotProfile;
   g_backupSnapshotJson1 = g_cycleSnapshotJson1;
   g_backupSnapshotJson2 = g_cycleSnapshotJson2;
   g_backupSnapshotJson3 = g_cycleSnapshotJson3;
   g_backupSnapshotJson4 = g_cycleSnapshotJson4;
   g_backupSnapshotJson5 = g_cycleSnapshotJson5;
   g_backupSnapshotRevision1 = g_cycleSnapshotRevision1;
   g_backupSnapshotRevision2 = g_cycleSnapshotRevision2;
   g_backupSnapshotRevision3 = g_cycleSnapshotRevision3;
   g_backupSnapshotRevision4 = g_cycleSnapshotRevision4;
   g_backupSnapshotRevision5 = g_cycleSnapshotRevision5;
   g_backupGenerationRevision = g_cycleGenerationRevision;
   g_backupExpectedRevision1 = g_expectedRevision1;
   g_backupExpectedRevision2 = g_expectedRevision2;
   g_backupExpectedRevision3 = g_expectedRevision3;
   g_backupExpectedRevision4 = g_expectedRevision4;
   g_backupExpectedRevision5 = g_expectedRevision5;
   g_backupLastRevision1 = g_lastRevision1;
   g_backupLastRevision2 = g_lastRevision2;
   g_backupLastRevision3 = g_lastRevision3;
   g_backupLastRevision4 = g_lastRevision4;
   g_backupLastRevision5 = g_lastRevision5;
   g_backupLastFullReconcile1 = g_lastFullReconcile1;
   g_backupLastFullReconcile2 = g_lastFullReconcile2;
   g_backupLastFullReconcile3 = g_lastFullReconcile3;
   g_backupLastFullReconcile4 = g_lastFullReconcile4;
   g_backupLastFullReconcile5 = g_lastFullReconcile5;
}

void ClearCycleBackupState()
{
   g_cycleBackupActive = false;
   g_backupProfile = PROFILE_NONE;
   g_backupSnapshotActive = false;
   g_backupSnapshotProfile = PROFILE_NONE;
   g_backupSnapshotJson1 = "";
   g_backupSnapshotJson2 = "";
   g_backupSnapshotJson3 = "";
   g_backupSnapshotJson4 = "";
   g_backupSnapshotJson5 = "";
   g_backupSnapshotRevision1 = "";
   g_backupSnapshotRevision2 = "";
   g_backupSnapshotRevision3 = "";
   g_backupSnapshotRevision4 = "";
   g_backupSnapshotRevision5 = "";
   g_backupGenerationRevision = "";
   g_backupExpectedRevision1 = "";
   g_backupExpectedRevision2 = "";
   g_backupExpectedRevision3 = "";
   g_backupExpectedRevision4 = "";
   g_backupExpectedRevision5 = "";
   g_backupLastRevision1 = "";
   g_backupLastRevision2 = "";
   g_backupLastRevision3 = "";
   g_backupLastRevision4 = "";
   g_backupLastRevision5 = "";
   g_backupLastFullReconcile1 = 0;
   g_backupLastFullReconcile2 = 0;
   g_backupLastFullReconcile3 = 0;
   g_backupLastFullReconcile4 = 0;
   g_backupLastFullReconcile5 = 0;
}

void BeginDataSourceCycle(ENUM_CHAN_SOURCE_PROFILE profile)
{
   g_activeProfile = profile;
   g_cycleSnapshotProfile = profile;
   g_cycleSnapshotActive = true;
   g_expectedRevision1 = g_cycleSnapshotRevision1;
   g_expectedRevision2 = g_cycleSnapshotRevision2;
   g_expectedRevision3 = g_cycleSnapshotRevision3;
   g_expectedRevision4 = g_cycleSnapshotRevision4;
   g_expectedRevision5 = g_cycleSnapshotRevision5;
   g_cycleTransactionStarted = true;
}

void CommitDataSource(ENUM_CHAN_SOURCE_PROFILE profile)
{
   g_activeProfile = profile;
   g_committedProfile = profile;
   g_cycleTransactionStarted = false;
   ClearCycleBackupState();
   PrintFormat("[DRAW_CHAN_SOURCE] ACTIVE_PROFILE_COMMITTED symbol=%s profile=%s", _Symbol, SourceProfileName(profile));
}

void InvalidateCycleSnapshot()
{
   g_cycleSnapshotActive = false;
   g_cycleSnapshotProfile = PROFILE_NONE;
   g_cycleSnapshotJson1 = "";
   g_cycleSnapshotJson2 = "";
   g_cycleSnapshotJson3 = "";
   g_cycleSnapshotJson4 = "";
   g_cycleSnapshotJson5 = "";
   g_cycleSnapshotRevision1 = "";
   g_cycleSnapshotRevision2 = "";
   g_cycleSnapshotRevision3 = "";
   g_cycleSnapshotRevision4 = "";
   g_cycleSnapshotRevision5 = "";
   g_cycleGenerationRevision = "";
   g_expectedRevision1 = "";
   g_expectedRevision2 = "";
   g_expectedRevision3 = "";
   g_expectedRevision4 = "";
   g_expectedRevision5 = "";
}

void RestoreCommittedCycle()
{
   if(!g_cycleTransactionStarted)
   {
      ClearCycleBackupState();
      return;
   }
   bool hadCommittedSnapshot = g_cycleBackupActive && g_backupSnapshotActive;
   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, false);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, false);
   InvalidateCycleSnapshot();
   ClearAllLineObjects();

   if(!hadCommittedSnapshot)
   {
      g_activeProfile = PROFILE_NONE;
      g_committedProfile = PROFILE_NONE;
      g_cycleTransactionStarted = false;
      ClearCycleBackupState();
      ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true);
      ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true);
      ChartRedraw();
      return;
   }

   g_activeProfile = g_backupProfile;
   g_committedProfile = g_backupProfile;
   g_cycleSnapshotProfile = g_backupSnapshotProfile;
   g_cycleSnapshotJson1 = g_backupSnapshotJson1;
   g_cycleSnapshotJson2 = g_backupSnapshotJson2;
   g_cycleSnapshotJson3 = g_backupSnapshotJson3;
   g_cycleSnapshotJson4 = g_backupSnapshotJson4;
   g_cycleSnapshotJson5 = g_backupSnapshotJson5;
   g_cycleSnapshotRevision1 = g_backupSnapshotRevision1;
   g_cycleSnapshotRevision2 = g_backupSnapshotRevision2;
   g_cycleSnapshotRevision3 = g_backupSnapshotRevision3;
   g_cycleSnapshotRevision4 = g_backupSnapshotRevision4;
   g_cycleSnapshotRevision5 = g_backupSnapshotRevision5;
   g_cycleGenerationRevision = g_backupGenerationRevision;
   g_expectedRevision1 = g_backupExpectedRevision1;
   g_expectedRevision2 = g_backupExpectedRevision2;
   g_expectedRevision3 = g_backupExpectedRevision3;
   g_expectedRevision4 = g_backupExpectedRevision4;
   g_expectedRevision5 = g_backupExpectedRevision5;
   g_cycleSnapshotActive = true;
   ResetLineRenderState();

   ENUM_DRAW_RESULT result = DRAW_UNCHANGED;
   result = DrawSegmentsFromJsonSlot("L0", JsonFileName1, Prefix1, DefaultColor1, LineWidth1, LineStyle1, g_lastRevision1, g_lastFullReconcile1);
   result = DrawSegmentsFromJsonSlot("L1", JsonFileName2, Prefix2, DefaultColor2, LineWidth2, LineStyle2, g_lastRevision2, g_lastFullReconcile2);
   result = DrawSegmentsFromJsonSlot("L2", JsonFileName3, Prefix3, DefaultColor3, LineWidth3, LineStyle3, g_lastRevision3, g_lastFullReconcile3);
   if(g_activeProfile == VER6_LEGACY)
   {
      ClearLineSlot("L3", Prefix4);
      ClearLineSlot("L4", Prefix5);
   }
   else
   {
      result = DrawSegmentsFromJsonSlot("L3", JsonFileName4, Prefix4, DefaultColor4, LineWidth4, LineStyle4, g_lastRevision4, g_lastFullReconcile4);
      result = DrawSegmentsFromJsonSlot("L4", JsonFileName5, Prefix5, DefaultColor5, LineWidth5, LineStyle5, g_lastRevision5, g_lastFullReconcile5);
   }
   g_lastRevision1 = g_backupLastRevision1;
   g_lastRevision2 = g_backupLastRevision2;
   g_lastRevision3 = g_backupLastRevision3;
   g_lastRevision4 = g_backupLastRevision4;
   g_lastRevision5 = g_backupLastRevision5;
   g_lastFullReconcile1 = g_backupLastFullReconcile1;
   g_lastFullReconcile2 = g_backupLastFullReconcile2;
   g_lastFullReconcile3 = g_backupLastFullReconcile3;
   g_lastFullReconcile4 = g_backupLastFullReconcile4;
   g_lastFullReconcile5 = g_backupLastFullReconcile5;
   g_cycleTransactionStarted = false;
   ClearCycleBackupState();
   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true);
   ChartRedraw();
}

void CancelUnstartedCycle()
{
   if(g_cycleTransactionStarted)
   {
      AbortCycleTransaction();
      return;
   }
   InvalidateCycleSnapshot();
   if(g_cycleBackupActive && g_backupSnapshotActive)
   {
      g_activeProfile = g_backupProfile;
      g_committedProfile = g_backupProfile;
      g_cycleSnapshotActive = true;
      g_cycleSnapshotProfile = g_backupSnapshotProfile;
      g_cycleSnapshotJson1 = g_backupSnapshotJson1;
      g_cycleSnapshotJson2 = g_backupSnapshotJson2;
      g_cycleSnapshotJson3 = g_backupSnapshotJson3;
      g_cycleSnapshotJson4 = g_backupSnapshotJson4;
      g_cycleSnapshotJson5 = g_backupSnapshotJson5;
      g_cycleSnapshotRevision1 = g_backupSnapshotRevision1;
      g_cycleSnapshotRevision2 = g_backupSnapshotRevision2;
      g_cycleSnapshotRevision3 = g_backupSnapshotRevision3;
      g_cycleSnapshotRevision4 = g_backupSnapshotRevision4;
      g_cycleSnapshotRevision5 = g_backupSnapshotRevision5;
      g_cycleGenerationRevision = g_backupGenerationRevision;
      g_expectedRevision1 = g_backupExpectedRevision1;
      g_expectedRevision2 = g_backupExpectedRevision2;
      g_expectedRevision3 = g_backupExpectedRevision3;
      g_expectedRevision4 = g_backupExpectedRevision4;
      g_expectedRevision5 = g_backupExpectedRevision5;
      g_lastRevision1 = g_backupLastRevision1;
      g_lastRevision2 = g_backupLastRevision2;
      g_lastRevision3 = g_backupLastRevision3;
      g_lastRevision4 = g_backupLastRevision4;
      g_lastRevision5 = g_backupLastRevision5;
      g_lastFullReconcile1 = g_backupLastFullReconcile1;
      g_lastFullReconcile2 = g_backupLastFullReconcile2;
      g_lastFullReconcile3 = g_backupLastFullReconcile3;
      g_lastFullReconcile4 = g_backupLastFullReconcile4;
      g_lastFullReconcile5 = g_backupLastFullReconcile5;
   }
   ClearCycleBackupState();
}

void AbortCycleTransaction()
{
   g_drawStage = 0;
   if(g_cycleTransactionStarted)
   {
      InvalidateCycleSnapshot();
      RestoreCommittedCycle();
   }
   else
      CancelUnstartedCycle();
   EventSetMillisecondTimer(50);
}

void WarnGeneration(string message)
{
   datetime now = TimeCurrent();
   if(g_lastGenerationWarning == 0 || now - g_lastGenerationWarning >= 5)
   {
      PrintFormat("[DRAW_CHAN_SOURCE] GENERATION_WAIT symbol=%s reason=%s", _Symbol, message);
      g_lastGenerationWarning = now;
   }
}

string SnapshotJsonForSlot(const string slotName)
{
   if(slotName == "L0") return g_cycleSnapshotJson1;
   if(slotName == "L1") return g_cycleSnapshotJson2;
   if(slotName == "L2") return g_cycleSnapshotJson3;
   if(slotName == "L3") return g_cycleSnapshotJson4;
   if(slotName == "L4") return g_cycleSnapshotJson5;
   return "";
}

string SnapshotRevisionForSlot(const string slotName)
{
   if(slotName == "L0") return g_cycleSnapshotRevision1;
   if(slotName == "L1") return g_cycleSnapshotRevision2;
   if(slotName == "L2") return g_cycleSnapshotRevision3;
   if(slotName == "L3") return g_cycleSnapshotRevision4;
   if(slotName == "L4") return g_cycleSnapshotRevision5;
   return "";
}

string SnapshotRevisionForStage(int stage)
{
   if(stage == 0) return g_cycleSnapshotRevision1;
   if(stage == 1) return g_cycleSnapshotRevision2;
   if(stage == 2) return g_cycleSnapshotRevision3;
   if(stage == 3) return g_cycleSnapshotRevision4;
   if(stage == 4) return g_cycleSnapshotRevision5;
   return "";
}

bool ReadAndValidateSnapshotSlot(
   ENUM_CHAN_SOURCE_PROFILE profile,
   const string slotName,
   const string expectedRevision,
   string &payload,
   string &actualRevision)
{
   payload = "";
   actualRevision = "";
   string fileName = ResolveProfileSlotFileName(profile, slotName);
   if(StringLen(fileName) == 0 || !ReadJsonFileText(fileName, payload))
      return false;
   payload = Trim(payload);
   if(StringLen(payload) == 0)
      return false;
   actualRevision = GetJsonValue(payload, "revision");
   if(StringLen(actualRevision) == 0 || actualRevision != expectedRevision)
      return false;
   int segPos = FindSegmentArrayPosition(payload);
   if(segPos < 0)
      return false;
   int bpos = StringFind(payload, "[", segPos);
   int epos = (bpos < 0 ? -1 : FindMatchingJsonChar(payload, bpos, 91, 93));
   if(bpos < 0 || epos < 0)
      return false;
   if(StringLen(GetJsonValue(payload, "segment_count")) == 0)
      return false;
   return true;
}

bool SnapshotSignatureMatchesSelection()
{
   if(!g_cycleSnapshotActive || g_cycleSnapshotProfile != g_selectedProfile)
      return false;
   if(g_selectedProfile == VER6_LEGACY)
      return g_selectedRevisionSignature == g_cycleSnapshotRevision1 + "|" + g_cycleSnapshotRevision2 + "|" + g_cycleSnapshotRevision3;
   return g_selectedRevisionSignature == g_cycleGenerationRevision;
}

bool CaptureCycleSnapshot(ENUM_CHAN_SOURCE_PROFILE profile)
{
   // Capture into locals/global staging first. g_cycleSnapshotActive is only
   // set after every required payload and revision has passed validation.
   if(SnapshotSignatureMatchesSelection())
      return true;

   g_cycleSnapshotActive = false;
   g_cycleSnapshotProfile = PROFILE_NONE;
   g_cycleSnapshotJson1 = "";
   g_cycleSnapshotJson2 = "";
   g_cycleSnapshotJson3 = "";
   g_cycleSnapshotJson4 = "";
   g_cycleSnapshotJson5 = "";
   g_cycleSnapshotRevision1 = "";
   g_cycleSnapshotRevision2 = "";
   g_cycleSnapshotRevision3 = "";
   g_cycleSnapshotRevision4 = "";
   g_cycleSnapshotRevision5 = "";

   string markerJson = "";
   string expected1 = "";
   string expected2 = "";
   string expected3 = "";
   string expected4 = "";
   string expected5 = "";
   string markerRevision = "";
   if(profile == VER6_LEGACY)
   {
      expected1 = ProbeProfileSlotRevision(profile, "L0");
      expected2 = ProbeProfileSlotRevision(profile, "L1");
      expected3 = ProbeProfileSlotRevision(profile, "L2");
      if(StringLen(expected1) == 0 || StringLen(expected2) == 0 || StringLen(expected3) == 0)
         return false;
      if(expected1 + "|" + expected2 + "|" + expected3 != g_selectedRevisionSignature)
         return false;
   }
   else
   {
      string markerFile = ResolveProfileGenerationFileName(profile);
      if(!ReadJsonFileText(markerFile, markerJson))
         return false;
      if(GetJsonValue(markerJson, "schema_version") != "sidepath_mt5_generation_v1")
         return false;
      string revisions = ExtractJsonObjectByKey(markerJson, "segment_level_revisions");
      markerRevision = GetJsonValue(markerJson, "revision");
      expected1 = GetJsonValue(revisions, "L0");
      expected2 = GetJsonValue(revisions, "L1");
      expected3 = GetJsonValue(revisions, "L2");
      expected4 = GetJsonValue(revisions, "L3");
      expected5 = GetJsonValue(revisions, "L4");
      if(StringLen(markerRevision) == 0 || StringLen(expected1) == 0 || StringLen(expected2) == 0 || StringLen(expected3) == 0 || StringLen(expected4) == 0 || StringLen(expected5) == 0)
         return false;
      if(markerRevision != g_selectedRevisionSignature)
         return false;
   }

   string actualRevision = "";
   if(!ReadAndValidateSnapshotSlot(profile, "L0", expected1, g_cycleSnapshotJson1, actualRevision)) return false;
   g_cycleSnapshotRevision1 = actualRevision;
   if(!ReadAndValidateSnapshotSlot(profile, "L1", expected2, g_cycleSnapshotJson2, actualRevision)) return false;
   g_cycleSnapshotRevision2 = actualRevision;
   if(!ReadAndValidateSnapshotSlot(profile, "L2", expected3, g_cycleSnapshotJson3, actualRevision)) return false;
   g_cycleSnapshotRevision3 = actualRevision;
   if(profile == VER6_LEGACY)
   {
      g_cycleSnapshotRevision4 = "";
      g_cycleSnapshotRevision5 = "";
   }
   else
   {
      if(!ReadAndValidateSnapshotSlot(profile, "L3", expected4, g_cycleSnapshotJson4, actualRevision)) return false;
      g_cycleSnapshotRevision4 = actualRevision;
      if(!ReadAndValidateSnapshotSlot(profile, "L4", expected5, g_cycleSnapshotJson5, actualRevision)) return false;
      g_cycleSnapshotRevision5 = actualRevision;
   }

   if(profile == VER6_LEGACY)
   {
      if(g_cycleSnapshotRevision1 + "|" + g_cycleSnapshotRevision2 + "|" + g_cycleSnapshotRevision3 != g_selectedRevisionSignature)
         return false;
   }
   else
   {
      string markerAfter = "";
      string markerAfterJson = "";
      if(!ReadJsonFileText(ResolveProfileGenerationFileName(profile), markerAfterJson))
         return false;
      if(GetJsonValue(markerAfterJson, "schema_version") != "sidepath_mt5_generation_v1")
         return false;
      markerAfter = GetJsonValue(markerAfterJson, "revision");
      if(markerAfter != g_selectedRevisionSignature)
         return false;
      string revisionsAfter = ExtractJsonObjectByKey(markerAfterJson, "segment_level_revisions");
      if(GetJsonValue(revisionsAfter, "L0") != g_cycleSnapshotRevision1 ||
         GetJsonValue(revisionsAfter, "L1") != g_cycleSnapshotRevision2 ||
         GetJsonValue(revisionsAfter, "L2") != g_cycleSnapshotRevision3 ||
         GetJsonValue(revisionsAfter, "L3") != g_cycleSnapshotRevision4 ||
         GetJsonValue(revisionsAfter, "L4") != g_cycleSnapshotRevision5)
         return false;
      for(int stageAfter = 0; stageAfter < 5; stageAfter++)
      {
         string slotAfter = "L" + IntegerToString(stageAfter);
         if(ProbeProfileSlotRevision(profile, slotAfter) != SnapshotRevisionForSlot(slotAfter))
            return false;
      }
   }

   if(profile != VER6_LEGACY)
      g_cycleGenerationRevision = markerRevision;
   else
      g_cycleGenerationRevision = "";
   g_expectedRevision1 = g_cycleSnapshotRevision1;
   g_expectedRevision2 = g_cycleSnapshotRevision2;
   g_expectedRevision3 = g_cycleSnapshotRevision3;
   g_expectedRevision4 = g_cycleSnapshotRevision4;
   g_expectedRevision5 = g_cycleSnapshotRevision5;
   g_cycleSnapshotProfile = profile;
   g_cycleSnapshotActive = true;
   return true;
}

string ExpectedRevisionForStage(int stage)
{
   if(stage == 0) return g_expectedRevision1;
   if(stage == 1) return g_expectedRevision2;
   if(stage == 2) return g_expectedRevision3;
   if(stage == 3) return g_expectedRevision4;
   if(stage == 4) return g_expectedRevision5;
   return "";
}

string ActualRevisionForStage(int stage)
{
   if(stage == 0) return ProbeProfileSlotRevision(g_activeProfile, "L0");
   if(stage == 1) return ProbeProfileSlotRevision(g_activeProfile, "L1");
   if(stage == 2) return ProbeProfileSlotRevision(g_activeProfile, "L2");
   if(stage == 3) return ProbeProfileSlotRevision(g_activeProfile, "L3");
   if(stage == 4) return ProbeProfileSlotRevision(g_activeProfile, "L4");
   return "";
}

bool GenerationSlotReady(int stage)
{
   if(!g_cycleSnapshotActive || stage >= 5)
      return g_cycleSnapshotActive;
   if(g_activeProfile == VER6_LEGACY && stage >= 3)
      return true;
   return SnapshotRevisionForStage(stage) == ExpectedRevisionForStage(stage);
}

bool GenerationMarkerUnchanged()
{
   if(g_activeProfile == VER6_LEGACY)
   {
      return ActualRevisionForStage(0) == g_cycleSnapshotRevision1 &&
             ActualRevisionForStage(1) == g_cycleSnapshotRevision2 &&
             ActualRevisionForStage(2) == g_cycleSnapshotRevision3;
   }
   string json = "";
   if(!ReadJsonFileText(ResolveProfileGenerationFileName(g_activeProfile), json))
      return false;
   if(GetJsonValue(json, "schema_version") != "sidepath_mt5_generation_v1" ||
      GetJsonValue(json, "revision") != g_cycleGenerationRevision)
      return false;
   string revisions = ExtractJsonObjectByKey(json, "segment_level_revisions");
   for(int stage = 0; stage < 5; stage++)
   {
      string slotName = "L" + IntegerToString(stage);
      if(GetJsonValue(revisions, slotName) != SnapshotRevisionForStage(stage) ||
         ActualRevisionForStage(stage) != SnapshotRevisionForStage(stage))
         return false;
   }
   return true;
}

bool SelectDataSource()
{
   g_selectedProfile = PROFILE_NONE;
   g_selectedProbeStatus = SOURCE_PROBE_INVALID;
   g_selectedFreshness = 0;
   g_selectedRevisionSignature = "";

   ENUM_SOURCE_PROBE_STATUS status = SOURCE_PROBE_INVALID;
   datetime freshness = 0;
   string revision = "";
   if(SourceMode != PROFILE_NONE)
   {
      status = ProbeDataSourceCandidate(SourceMode, freshness, revision);
      if(status != SOURCE_PROBE_VALID)
      {
         WarnSourceWait(status == SOURCE_PROBE_PENDING ? "forced source pending second probe" : "forced source invalid");
         return false;
      }
      g_selectedProfile = SourceMode;
      g_selectedProbeStatus = status;
      g_selectedFreshness = freshness;
      g_selectedRevisionSignature = revision;
      return true;
   }

   ENUM_CHAN_SOURCE_PROFILE candidates[3];
   candidates[0] = VER7_CANONICAL;
   candidates[1] = VER6_SIDEPATH;
   candidates[2] = VER6_LEGACY;
   bool found = false;
   ENUM_CHAN_SOURCE_PROFILE best = PROFILE_NONE;
   datetime bestFreshness = 0;
   string bestRevision = "";
   bool legacyPending = false;
   datetime pendingFreshness = 0;
   string pendingRevision = "";
   for(int i = 0; i < 3; i++)
   {
      datetime candidateFreshness = 0;
      string candidateRevision = "";
      ENUM_SOURCE_PROBE_STATUS candidateStatus = ProbeDataSourceCandidate(candidates[i], candidateFreshness, candidateRevision);
      if(candidates[i] == VER6_LEGACY && candidateStatus == SOURCE_PROBE_PENDING)
      {
         legacyPending = true;
         pendingFreshness = candidateFreshness;
         pendingRevision = candidateRevision;
      }
      if(candidateStatus != SOURCE_PROBE_VALID)
         continue;
      if(!found || candidateFreshness > bestFreshness ||
         (candidateFreshness == bestFreshness && candidates[i] < best))
      {
         found = true;
         best = candidates[i];
         bestFreshness = candidateFreshness;
         bestRevision = candidateRevision;
      }
   }

   if(legacyPending && (!found || pendingFreshness > bestFreshness))
   {
      WarnSourceWait("legacy pending snapshot is newer than current valid generation");
      return false;
   }
   if(!found)
   {
      WarnSourceWait("no valid canonical, sidepath, or legacy snapshot");
      return false;
   }
   g_selectedProfile = best;
   g_selectedProbeStatus = SOURCE_PROBE_VALID;
   g_selectedFreshness = bestFreshness;
   g_selectedRevisionSignature = bestRevision;
   return true;
}

bool PrepareActiveCycle()
{
   if(!SelectDataSource())
   {
      EventSetMillisecondTimer(50);
      return false;
   }
   SaveCommittedCycle();
   if(!CaptureCycleSnapshot(g_selectedProfile))
   {
      WarnSourceWait("selected source failed immutable snapshot capture");
      CancelUnstartedCycle();
      return false;
   }
   BeginDataSourceCycle(g_selectedProfile);
   return true;
}

void AbortStagingChanges(
   string &names[],
   bool &existed[],
   datetime &oldT1[],
   datetime &oldT2[],
   double &oldP1[],
   double &oldP2[],
   long &oldColor[],
   long &oldWidth[],
   long &oldStyle[],
   int count)
{
   for(int i = count - 1; i >= 0; i--)
   {
      if(existed[i])
      {
         if(ObjectFind(0, names[i]) >= 0)
         {
            SetObjectPoint(names[i], 0, oldT1[i], oldP1[i]);
            SetObjectPoint(names[i], 1, oldT2[i], oldP2[i]);
            ObjectSetInteger(0, names[i], OBJPROP_COLOR, oldColor[i]);
            ObjectSetInteger(0, names[i], OBJPROP_WIDTH, oldWidth[i]);
            ObjectSetInteger(0, names[i], OBJPROP_STYLE, oldStyle[i]);
         }
      }
      else if(ObjectFind(0, names[i]) >= 0)
         ObjectDelete(0, names[i]);
   }
   PrintFormat("[DRAW_CHAN_SOURCE] STAGING_ABORT restored=%d", count);
}

ENUM_DRAW_RESULT DrawSegmentsFromJsonSlot(
   const string slotName,
   const string jsonFileName,
   const string prefix,
   const color lineColor,
   const int lineWidth,
   const ENUM_LINE_STYLE lineStyle,
   string &lastRevision,
   datetime &lastFullReconcile)
{
   if(IsStopped())
      return DRAW_FAILED;

   string fileName = ResolveActiveSlotJsonFileName(slotName, jsonFileName);
   if(StringLen(fileName) == 0)
      return DRAW_FAILED;

   string actualPrefix = BuildSlotPrefix(prefix, slotName);
   string metaName = BuildMetaObjectName(actualPrefix, slotName);
   string renderFingerprint = BuildRenderStateFingerprint(fileName, actualPrefix, lineColor, lineWidth, lineStyle);

   string cachedFingerprint = "";
   string cachedRevision = "";
   int cachedObjectCount = 0;
   bool hasMeta = TryReadSlotMeta(metaName, cachedFingerprint, cachedRevision, cachedObjectCount);
   datetime now = TimeLocal();
   bool reconcileDue = FullReconcileSeconds > 0 &&
      (lastFullReconcile == 0 || now - lastFullReconcile >= FullReconcileSeconds);
   string probeRevision = "";
   string revisionProbe = "";
   bool snapshotReady = g_cycleSnapshotActive && g_cycleSnapshotProfile == g_activeProfile && StringLen(SnapshotJsonForSlot(slotName)) > 0;
   if(snapshotReady)
   {
      revisionProbe = SnapshotJsonForSlot(slotName);
      probeRevision = SnapshotRevisionForSlot(slotName);
   }
   else if(ReadJsonFilePrefix(fileName, RevisionProbeBytes, revisionProbe))
   {
      probeRevision = GetJsonValue(revisionProbe, "revision");
      string knownRevision = lastRevision;
      if(knownRevision == "" && hasMeta && cachedFingerprint == renderFingerprint)
         knownRevision = cachedRevision;
      if(!reconcileDue && probeRevision != "" && probeRevision == knownRevision)
      {
         if(TrustCachedObjectsOnSwitch || SlotObjectsExist(actualPrefix, cachedObjectCount))
         {
            lastRevision = probeRevision;
            return DRAW_UNCHANGED;
         }
      }
   }

   string json = "";
   // A changed or unverified revision must reconcile the complete array.
   // V30 source closure can revise historical rows outside any fixed tail.
   if(snapshotReady)
      json = SnapshotJsonForSlot(slotName);
   else if(!ReadJsonFileText(fileName, json))
   {
      PrintFormat("[%s] 无法打开 JSON 文件: %s (请放在 MQL5/Files/)", slotName, fileName);
      return DRAW_FAILED;
   }

   json = Trim(json);
   if(StringLen(json) == 0)
   {
      PrintFormat("[%s] JSON 文件为空: %s", slotName, fileName);
      return DRAW_FAILED;
   }

   string revision = GetJsonValue(json, "revision");
   if(revision != "")
   {
      if(!reconcileDue && hasMeta && cachedFingerprint == renderFingerprint && cachedRevision == revision)
      {
         if(TrustCachedObjectsOnSwitch || SlotObjectsExist(actualPrefix, cachedObjectCount))
         {
            lastRevision = revision;
             return DRAW_UNCHANGED;
         }
      }
   }

   string inner = json;
   {
      int segPos = FindSegmentArrayPosition(json);
      if(segPos < 0)
      {
         PrintFormat("[%s] JSON 中没有可绘制的 segments 字段: %s", slotName, fileName);
         return DRAW_FAILED;
      }
      int bpos = StringFind(json, "[", segPos);
      int epos = (bpos < 0 ? -1 : FindMatchingJsonChar(json, bpos, 91, 93));
      if(bpos < 0 || epos < 0)
      {
         PrintFormat("[%s] segments 数组格式错误: %s", slotName, fileName);
          return DRAW_FAILED;
      }
      inner = StringSubstr(json, bpos + 1, epos - bpos - 1);
   }

   string previewInner = ExtractJsonArrayByKey(json, "preview_segments");
   if(StringLen(Trim(previewInner)) > 0)
   {
      if(StringLen(Trim(inner)) > 0)
         inner += ",";
      inner += previewInner;
   }

   string stagedNames[];
   bool stagedExisted[];
   datetime stagedOldT1[];
   datetime stagedOldT2[];
   double stagedOldP1[];
   double stagedOldP2[];
   long stagedOldColor[];
   long stagedOldWidth[];
   long stagedOldStyle[];
   int stagedCount = 0;
   int expectedCount = (int)StringToInteger(GetJsonValue(json, "segment_count"))
      + (int)StringToInteger(GetJsonValue(json, "preview_segment_count"));
   int stagingCapacity = MathMax(expectedCount, 1);
   ArrayResize(stagedNames, stagingCapacity);
   ArrayResize(stagedExisted, stagingCapacity);
   ArrayResize(stagedOldT1, stagingCapacity);
   ArrayResize(stagedOldT2, stagingCapacity);
   ArrayResize(stagedOldP1, stagingCapacity);
   ArrayResize(stagedOldP2, stagingCapacity);
   ArrayResize(stagedOldColor, stagingCapacity);
   ArrayResize(stagedOldWidth, stagingCapacity);
   ArrayResize(stagedOldStyle, stagingCapacity);
   // ---- 增量更新：按索引对比，只改变化的部分 ----
   int p = 0;
   int created = 0;
   int newObjects = 0;
   int updated = 0;
   int skipped = 0;
   while(true)
   {
      if(IsStopped())
      {
         AbortStagingChanges(stagedNames, stagedExisted, stagedOldT1, stagedOldT2, stagedOldP1, stagedOldP2,
                             stagedOldColor, stagedOldWidth, stagedOldStyle, stagedCount);
         return DRAW_FAILED;
      }

      int ostart = StringFind(inner, StringFormat("%c", 123), p);
      if(ostart < 0) break;
      int oend = FindMatchingJsonChar(inner, ostart, 123, 125);
      if(oend < 0)
      {
         PrintFormat("[%s] STAGING_ABORT incomplete segment object", slotName);
         AbortStagingChanges(stagedNames, stagedExisted, stagedOldT1, stagedOldT2, stagedOldP1, stagedOldP2,
                             stagedOldColor, stagedOldWidth, stagedOldStyle, stagedCount);
         return DRAW_FAILED;
      }
      string obj = StringSubstr(inner, ostart + 1, oend - ostart - 1);
      p = oend + 1;

      string t1s = GetJsonValue(obj, "t1");
      string p1s = GetJsonValue(obj, "p1");
      string t2s = GetJsonValue(obj, "t2");
      string p2s = GetJsonValue(obj, "p2");

      datetime dt1 = ParseDateTime(t1s);
      datetime dt2 = ParseDateTime(t2s);
      if(dt1 == 0 || dt2 == 0)
      {
         PrintFormat("[%s] STAGING_ABORT invalid segment coordinates", slotName);
         AbortStagingChanges(stagedNames, stagedExisted, stagedOldT1, stagedOldT2, stagedOldP1, stagedOldP2,
                             stagedOldColor, stagedOldWidth, stagedOldStyle, stagedCount);
         return DRAW_FAILED;
      }

      double p1 = (p1s == "" ? 0.0 : StringToDouble(p1s));
      double p2 = (p2s == "" ? 0.0 : StringToDouble(p2s));
      bool isSure = JsonBoolValue(obj, "is_sure", true);
      bool displayOnly = JsonBoolValue(obj, "display_only", false);
      ENUM_LINE_STYLE resolvedLineStyle = displayOnly ? STYLE_DASH : (isSure ? lineStyle : IncompleteLineStyle);
      int resolvedLineWidth = displayOnly ? 1 : (isSure ? lineWidth : MathMax(1, IncompleteLineWidth));

      string objName = actualPrefix + IntegerToString(created);
      int exists = ObjectFind(0, objName);

      if(stagedCount >= stagingCapacity)
      {
         PrintFormat("[%s] STAGING_ABORT segment count exceeds declared capacity", slotName);
         AbortStagingChanges(stagedNames, stagedExisted, stagedOldT1, stagedOldT2, stagedOldP1, stagedOldP2,
                             stagedOldColor, stagedOldWidth, stagedOldStyle, stagedCount);
         return DRAW_FAILED;
      }
      stagedNames[stagedCount] = objName;
      stagedExisted[stagedCount] = (exists >= 0);
      if(exists >= 0)
      {
         stagedOldT1[stagedCount] = GetObjectPointTime(objName, 0);
         stagedOldT2[stagedCount] = GetObjectPointTime(objName, 1);
         stagedOldP1[stagedCount] = GetObjectPointPrice(objName, 0);
         stagedOldP2[stagedCount] = GetObjectPointPrice(objName, 1);
         stagedOldColor[stagedCount] = ObjectGetInteger(0, objName, OBJPROP_COLOR);
         stagedOldWidth[stagedCount] = ObjectGetInteger(0, objName, OBJPROP_WIDTH);
         stagedOldStyle[stagedCount] = ObjectGetInteger(0, objName, OBJPROP_STYLE);
      }
      stagedCount++;

      if(exists >= 0)
      {
         // 对象已存在：检查坐标是否变化，变化才更新
         datetime curT1 = GetObjectPointTime(objName, 0);
         datetime curT2 = GetObjectPointTime(objName, 1);
         double curP1 = GetObjectPointPrice(objName, 0);
         double curP2 = GetObjectPointPrice(objName, 1);

         bool coordsMatch = (curT1 == dt1 && curT2 == dt2
                             && SamePrice(curP1, p1)
                             && SamePrice(curP2, p2));

         if(!coordsMatch)
         {
            SetObjectPoint(objName, 0, dt1, p1);
            SetObjectPoint(objName, 1, dt2, p2);
            updated++;
         }

         // 样式属性（基于 is_sure 可能变化）
         int curColor = (int)ObjectGetInteger(0, objName, OBJPROP_COLOR);
         int curWidth = (int)ObjectGetInteger(0, objName, OBJPROP_WIDTH);
         int curStyle = (int)ObjectGetInteger(0, objName, OBJPROP_STYLE);
         if(curColor != (int)lineColor)
            ObjectSetInteger(0, objName, OBJPROP_COLOR, lineColor);
         if(curWidth != resolvedLineWidth)
            ObjectSetInteger(0, objName, OBJPROP_WIDTH, resolvedLineWidth);
         if(curStyle != (int)resolvedLineStyle)
            ObjectSetInteger(0, objName, OBJPROP_STYLE, resolvedLineStyle);

         if(coordsMatch && curColor == (int)lineColor && curWidth == resolvedLineWidth && curStyle == (int)resolvedLineStyle)
            skipped++;
      }
      else
      {
         // 对象不存在：创建新对象
         if(!ObjectCreate(0, objName, OBJ_TREND, 0, dt1, p1, dt2, p2))
         {
            PrintFormat("[%s] 创建对象失败: %s, err=%d", slotName, objName, GetLastError());
            // Abort when the chart rejects object creation; retrying the same name
            // for every remaining segment creates a severe log/CPU storm.
             PrintFormat("[%s] STAGING_ABORT object creation failed", slotName);
             AbortStagingChanges(stagedNames, stagedExisted, stagedOldT1, stagedOldT2, stagedOldP1, stagedOldP2,
                                 stagedOldColor, stagedOldWidth, stagedOldStyle, stagedCount);
            return DRAW_FAILED;
         }

         ObjectSetInteger(0, objName, OBJPROP_COLOR, lineColor);
         ObjectSetInteger(0, objName, OBJPROP_WIDTH, resolvedLineWidth);
         ObjectSetInteger(0, objName, OBJPROP_STYLE, resolvedLineStyle);
         ObjectSetInteger(0, objName, OBJPROP_RAY_RIGHT, false);
         ObjectSetInteger(0, objName, OBJPROP_SELECTABLE, false);
         ObjectSetInteger(0, objName, OBJPROP_HIDDEN, false);
         newObjects++;
      }

      created++;
   }

   if(created != expectedCount)
   {
      PrintFormat("[%s] STAGING_ABORT segment_count mismatch: expected=%d parsed=%d", slotName, expectedCount, created);
      AbortStagingChanges(stagedNames, stagedExisted, stagedOldT1, stagedOldT2, stagedOldP1, stagedOldP2,
                          stagedOldColor, stagedOldWidth, stagedOldStyle, stagedCount);
      return DRAW_FAILED;
   }

   // 删除多余对象（JSON中已不存在的段）
   int deleted = 0;
   for(int i = created; ; i++)
   {
      string objName = actualPrefix + IntegerToString(i);
      if(ObjectFind(0, objName) < 0)
         break;
      ObjectDelete(0, objName);
      deleted++;
   }

   if(revision != "")
      lastRevision = revision;
   lastFullReconcile = now;

   WriteSlotMeta(metaName, renderFingerprint, revision, created);

   PrintFormat("[%s] 绘制完成（总数=%d 新建=%d 更新=%d 跳过=%d 删除=%d 文件=%s）",
               slotName, created, newObjects, updated, skipped, deleted, fileName);
   return (newObjects > 0 || updated > 0 || deleted > 0) ? DRAW_UPDATED : DRAW_UNCHANGED;
}


bool ShouldRenderBspAction(string action)
{
   action = Trim(action);
   if(action == "enter")
      return ShowBspEnterSignals;
   if(action == "prepare")
      return ShowBspPrepareSignals;
   if(action == "wait")
      return ShowBspWaitSignals;
   return false;
}

string ResolveBspSide(string side, string eventType)
{
   side = Trim(side);
   if(side == "buy" || side == "sell")
      return side;
   if(StringFind(eventType, "buy") >= 0)
      return "buy";
   if(StringFind(eventType, "sell") >= 0)
      return "sell";
   return "";
}

color ResolveBspColor(string side, string action)
{
   if(side == "buy")
      return BspBuyColor;
   if(side == "sell")
      return BspSellColor;
   if(action == "prepare")
      return BspPrepareColor;
   return clrWhite;
}

string BspActionLabel(string action)
{
   if(action == "enter")
      return "进";
   if(action == "prepare")
      return "备";
   if(action == "wait")
      return "等";
   return action;
}

string BspSideLabel(string side)
{
   if(side == "buy")
      return "买";
   if(side == "sell")
      return "卖";
   return side;
}

string BspEventTypeLabel(string eventType)
{
   eventType = Trim(eventType);
   if(eventType == "third_buy")
      return "三买";
   if(eventType == "third_sell")
      return "三卖";
   if(eventType == "second_buy")
      return "二买";
   if(eventType == "second_sell")
      return "二卖";
   if(eventType == "first_buy_divergence")
      return "一买背";
   if(eventType == "first_sell_divergence")
      return "一卖背";
   if(eventType == "center_below_zd_buy")
      return "中枢下买";
   if(eventType == "center_above_zg_sell")
      return "中枢上卖";
   return eventType;
}

string BspL0Label(string l0Name)
{
   l0Name = Trim(l0Name);
   if(StringFind(l0Name, "seg") == 0)
      return StringSubstr(l0Name, 3);
   return l0Name;
}

bool SetIntegerPropertyIfDifferent(string objName, ENUM_OBJECT_PROPERTY_INTEGER propertyId, long value)
{
   long currentValue = ObjectGetInteger(0, objName, propertyId);
   if(currentValue == value)
      return false;
   ObjectSetInteger(0, objName, propertyId, value);
   return true;
}

bool SetStringPropertyIfDifferent(string objName, ENUM_OBJECT_PROPERTY_STRING propertyId, string value)
{
   string currentValue = ObjectGetString(0, objName, propertyId);
   if(currentValue == value)
      return false;
   ObjectSetString(0, objName, propertyId, value);
   return true;
}

void UpsertBspArrow(
   string arrowName,
   datetime anchorTime,
   double arrowPrice,
   int arrowCode,
   color markerColor,
   int &newObjects,
   int &updatedObjects,
   int &skippedObjects)
{
   if(ObjectFind(0, arrowName) < 0)
   {
      if(!ObjectCreate(0, arrowName, OBJ_ARROW, 0, anchorTime, arrowPrice))
      {
         PrintFormat("[BSP] 创建箭头失败: %s, err=%d", arrowName, GetLastError());
         return;
      }

      ObjectSetInteger(0, arrowName, OBJPROP_ARROWCODE, arrowCode);
      ObjectSetInteger(0, arrowName, OBJPROP_COLOR, markerColor);
      ObjectSetInteger(0, arrowName, OBJPROP_WIDTH, BspArrowSize);
      ObjectSetInteger(0, arrowName, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, arrowName, OBJPROP_HIDDEN, false);
      newObjects++;
      return;
   }

   bool changed = false;
   changed = SetObjectPointIfDifferent(arrowName, 0, anchorTime, arrowPrice) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_ARROWCODE, arrowCode) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_COLOR, markerColor) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_WIDTH, BspArrowSize) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_SELECTABLE, false) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_HIDDEN, false) || changed;

   if(changed)
      updatedObjects++;
   else
      skippedObjects++;
}

void UpsertBspText(
   string textName,
   datetime anchorTime,
   double textPrice,
   string labelText,
   color markerColor,
   int &newObjects,
   int &updatedObjects,
   int &skippedObjects)
{
   if(ObjectFind(0, textName) < 0)
   {
      if(!ObjectCreate(0, textName, OBJ_TEXT, 0, anchorTime, textPrice))
      {
         PrintFormat("[BSP] 创建文字失败: %s, err=%d", textName, GetLastError());
         return;
      }

      ObjectSetString(0, textName, OBJPROP_TEXT, labelText);
      ObjectSetString(0, textName, OBJPROP_FONT, "Arial");
      ObjectSetInteger(0, textName, OBJPROP_FONTSIZE, BspTextFontSize);
      ObjectSetInteger(0, textName, OBJPROP_COLOR, markerColor);
      ObjectSetInteger(0, textName, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, textName, OBJPROP_HIDDEN, false);
      newObjects++;
      return;
   }

   bool changed = false;
   changed = SetObjectPointIfDifferent(textName, 0, anchorTime, textPrice) || changed;
   changed = SetStringPropertyIfDifferent(textName, OBJPROP_TEXT, labelText) || changed;
   changed = SetStringPropertyIfDifferent(textName, OBJPROP_FONT, "Arial") || changed;
   changed = SetIntegerPropertyIfDifferent(textName, OBJPROP_FONTSIZE, BspTextFontSize) || changed;
   changed = SetIntegerPropertyIfDifferent(textName, OBJPROP_COLOR, markerColor) || changed;
   changed = SetIntegerPropertyIfDifferent(textName, OBJPROP_SELECTABLE, false) || changed;
   changed = SetIntegerPropertyIfDifferent(textName, OBJPROP_HIDDEN, false) || changed;

   if(changed)
      updatedObjects++;
   else
      skippedObjects++;
}

int DeleteStaleBspObjects(string actualPrefix, int renderedSignalCount)
{
   int deleted = 0;
   string arrowHead = actualPrefix + "arrow_";
   string textHead = actualPrefix + "text_";

   int total = ObjectsTotal(0);
   for(int i = total - 1; i >= 0; i--)
   {
      string objName = ObjectName(0, i);
      int objectIndex = IndexedObjectSuffix(objName, arrowHead);
      if(objectIndex < 0)
         objectIndex = IndexedObjectSuffix(objName, textHead);

      if(objectIndex >= renderedSignalCount)
      {
         ObjectDelete(0, objName);
         deleted++;
      }
   }
   return deleted;
}

int DrawBspEventObjectsFromArray(
   string inner,
   string actualPrefix,
   int renderedSignalCount,
   int &newObjects,
   int &updatedObjects,
   int &skippedObjects)
{
   int p = 0;
   while(true)
   {
      int ostart = StringFind(inner, "{", p);
      if(ostart < 0)
         break;
      int oend = FindMatchingJsonChar(inner, ostart, 123, 125);
      if(oend < 0)
         break;
      string obj = StringSubstr(inner, ostart + 1, oend - ostart - 1);
      p = oend + 1;

      string action = Trim(GetJsonValue(obj, "entry_action"));
      if(!ShouldRenderBspAction(action))
         continue;

      string eventType = Trim(GetJsonValue(obj, "event_type"));
      string side = ResolveBspSide(GetJsonValue(obj, "event_side"), eventType);
      if(side != "buy" && side != "sell")
         continue;

      string timeText = GetJsonValue(obj, "anchor_time");
      string priceText = GetJsonValue(obj, "anchor_price");
      datetime anchorTime = ParseDateTime(timeText);
      double anchorPrice = (priceText == "" ? 0.0 : StringToDouble(priceText));
      if(anchorTime == 0 || anchorPrice == 0.0)
         continue;

      double sideShift = (side == "buy" ? -1.0 : 1.0);
      double arrowPrice = anchorPrice + sideShift * BspArrowOffsetPoints * _Point;
      double textPrice = anchorPrice + sideShift * BspTextOffsetPoints * _Point;
      color markerColor = ResolveBspColor(side, action);
      int arrowCode = (side == "buy" ? 233 : 234);

      string arrowName = actualPrefix + "arrow_" + IntegerToString(renderedSignalCount);
      UpsertBspArrow(arrowName, anchorTime, arrowPrice, arrowCode, markerColor, newObjects, updatedObjects, skippedObjects);

      string labelText = BspSideLabel(side) + "·" + BspActionLabel(action) + "·" + BspEventTypeLabel(eventType);
      string l0Name = GetJsonValue(obj, "anchor_l0_segment_name");
      if(StringLen(l0Name) > 0)
         labelText += "·" + BspL0Label(l0Name);

      string textName = actualPrefix + "text_" + IntegerToString(renderedSignalCount);
      UpsertBspText(textName, anchorTime, textPrice, labelText, markerColor, newObjects, updatedObjects, skippedObjects);

      renderedSignalCount++;
   }
   return renderedSignalCount;
}

int DrawBspRecentCaseObjects(
   string casesInner,
   string actualPrefix,
   int renderedSignalCount,
   int &newObjects,
   int &updatedObjects,
   int &skippedObjects)
{
   int p = 0;
   int consumedCases = 0;
   int maxCases = MathMax(1, BspDisplayCaseCount);
   while(consumedCases < maxCases)
   {
      int ostart = StringFind(casesInner, "{", p);
      if(ostart < 0)
         break;
      int oend = FindMatchingJsonChar(casesInner, ostart, 123, 125);
      if(oend < 0)
         break;
      string caseObj = StringSubstr(casesInner, ostart + 1, oend - ostart - 1);
      p = oend + 1;
      consumedCases++;

      string eventInner = ExtractJsonArrayByKey(caseObj, "l0_event_analysis");
      if(StringLen(eventInner) > 0)
         renderedSignalCount = DrawBspEventObjectsFromArray(eventInner, actualPrefix, renderedSignalCount, newObjects, updatedObjects, skippedObjects);
   }
   return renderedSignalCount;
}

bool DrawBspSignalsFromJson()
{
   string actualPrefix = BuildSlotPrefix(BspPrefix, "BSP");
   if(!ShowBspSignals)
   {
      DeleteOldPrefixedObjects(actualPrefix);
      g_lastBspSignature = "";
      return true;
   }

   string fileName = ResolveBspFlowJsonFileName();
   if(StringLen(fileName) == 0)
      return false;

   string json = "";
   if(!ReadJsonFileText(fileName, json))
   {
      PrintFormat("[BSP] bsp flow JSON open failed: %s", fileName);
      return false;
   }

   json = Trim(json);
   if(StringLen(json) == 0)
   {
      PrintFormat("[BSP] bsp flow JSON is empty: %s", fileName);
      return false;
   }

   string signature = fileName + "|" + IntegerToString(StringLen(json)) + "|" + IntegerToString(SimpleTextChecksum(json));
   if(signature == g_lastBspSignature)
      return false;

   string status = GetJsonValue(json, "status");
   if(status != "ok")
   {
      DeleteOldPrefixedObjects(actualPrefix);
      g_lastBspSignature = signature;
      PrintFormat("[BSP] bsp flow status=%s file=%s", status, fileName);
      return true;
   }

   int renderedSignals = 0;
   int newObjects = 0;
   int updatedObjects = 0;
   int skippedObjects = 0;
   string recentCases = ExtractJsonArrayByKey(json, "recent_cases");
   if(StringLen(recentCases) > 0)
      renderedSignals = DrawBspRecentCaseObjects(recentCases, actualPrefix, renderedSignals, newObjects, updatedObjects, skippedObjects);
   else
   {
      string selectedCase = ExtractJsonObjectByKey(json, "selected_case");
      string inner = "";
      if(StringLen(selectedCase) > 0)
         inner = ExtractJsonArrayByKey(selectedCase, "l0_event_analysis");
      if(StringLen(inner) == 0)
         inner = ExtractJsonArrayByKey(json, "l0_event_analysis");
      renderedSignals = DrawBspEventObjectsFromArray(inner, actualPrefix, renderedSignals, newObjects, updatedObjects, skippedObjects);
   }

   int deletedObjects = DeleteStaleBspObjects(actualPrefix, renderedSignals);
   g_lastBspSignature = signature;
   PrintFormat("[BSP] rendered %d signals from %s (new=%d updated=%d skipped=%d deleted=%d)",
               renderedSignals, fileName, newObjects, updatedObjects, skippedObjects, deletedObjects);
   return true;
}

bool DrawAllSegments()
{
   if(!PrepareActiveCycle())
      return false;

   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, false);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, false);

   bool refreshed = false;
   ENUM_DRAW_RESULT result = DRAW_UNCHANGED;
   result = DrawSegmentsFromJsonSlot("L0", JsonFileName1, Prefix1, DefaultColor1, LineWidth1, LineStyle1, g_lastRevision1, g_lastFullReconcile1);
   if(result == DRAW_FAILED) { ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true); ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true); return false; }
   refreshed = result == DRAW_UPDATED || refreshed;
   result = DrawSegmentsFromJsonSlot("L1", JsonFileName2, Prefix2, DefaultColor2, LineWidth2, LineStyle2, g_lastRevision2, g_lastFullReconcile2);
   if(result == DRAW_FAILED) { ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true); ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true); return false; }
   refreshed = result == DRAW_UPDATED || refreshed;
   result = DrawSegmentsFromJsonSlot("L2", JsonFileName3, Prefix3, DefaultColor3, LineWidth3, LineStyle3, g_lastRevision3, g_lastFullReconcile3);
   if(result == DRAW_FAILED) { ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true); ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true); return false; }
   refreshed = result == DRAW_UPDATED || refreshed;
   if(g_activeProfile == VER6_LEGACY)
   {
      ClearLineSlot("L3", Prefix4);
      ClearLineSlot("L4", Prefix5);
      refreshed = true;
   }
   else
   {
      result = DrawSegmentsFromJsonSlot("L3", JsonFileName4, Prefix4, DefaultColor4, LineWidth4, LineStyle4, g_lastRevision4, g_lastFullReconcile4);
      if(result == DRAW_FAILED) { ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true); ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true); return false; }
      refreshed = result == DRAW_UPDATED || refreshed;
      result = DrawSegmentsFromJsonSlot("L4", JsonFileName5, Prefix5, DefaultColor5, LineWidth5, LineStyle5, g_lastRevision5, g_lastFullReconcile5);
      if(result == DRAW_FAILED) { ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true); ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true); return false; }
      refreshed = result == DRAW_UPDATED || refreshed;
   }
   refreshed = DrawBspSignalsFromJson() || refreshed;

   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true);
   if(refreshed)
      ChartRedraw();
   return refreshed;
}

#include "ChanFractalBsp.mqh"

void DrawNextStage()
{
   if(IsStopped())
      return;

   if(g_drawStage == 0 && !PrepareActiveCycle())
      return;
   if(!GenerationSlotReady(g_drawStage))
   {
      WarnGeneration("immutable snapshot is not ready");
      AbortCycleTransaction();
      return;
   }

   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, false);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, false);

   ENUM_DRAW_RESULT result = DRAW_UNCHANGED;
   if(g_drawStage == 0)
      result = DrawSegmentsFromJsonSlot("L0", JsonFileName1, Prefix1, DefaultColor1, LineWidth1, LineStyle1, g_lastRevision1, g_lastFullReconcile1);
   else if(g_drawStage == 1)
      result = DrawSegmentsFromJsonSlot("L1", JsonFileName2, Prefix2, DefaultColor2, LineWidth2, LineStyle2, g_lastRevision2, g_lastFullReconcile2);
   else if(g_drawStage == 2)
      result = DrawSegmentsFromJsonSlot("L2", JsonFileName3, Prefix3, DefaultColor3, LineWidth3, LineStyle3, g_lastRevision3, g_lastFullReconcile3);
   else if(g_drawStage == 3)
   {
      if(g_activeProfile == VER6_LEGACY)
      {
         ClearLineSlot("L3", Prefix4);
         g_lastRevision4 = "";
         g_lastFullReconcile4 = 0;
         result = DRAW_UPDATED;
      }
      else
         result = DrawSegmentsFromJsonSlot("L3", JsonFileName4, Prefix4, DefaultColor4, LineWidth4, LineStyle4, g_lastRevision4, g_lastFullReconcile4);
   }
   else if(g_drawStage == 4)
   {
      if(g_activeProfile == VER6_LEGACY)
      {
         ClearLineSlot("L4", Prefix5);
         g_lastRevision5 = "";
         g_lastFullReconcile5 = 0;
         result = DRAW_UPDATED;
      }
      else
         result = DrawSegmentsFromJsonSlot("L4", JsonFileName5, Prefix5, DefaultColor5, LineWidth5, LineStyle5, g_lastRevision5, g_lastFullReconcile5);
   }
   else if(g_drawStage == 5)
      result = DrawBspSignalsFromJson() ? DRAW_UPDATED : DRAW_UNCHANGED;

   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true);
   if(result == DRAW_FAILED)
   {
      PrintFormat("[DRAW_CHAN_SOURCE] DRAW_FAILED stage=%d; aborting whole cycle", g_drawStage);
      AbortCycleTransaction();
      return;
   }

   g_drawStage++;
   if(g_drawStage >= 6)
   {
      if(!GenerationMarkerUnchanged())
      {
         WarnGeneration("source schema/map/revisions changed during draw cycle");
         AbortCycleTransaction();
         return;
      }
      CommitDataSource(g_activeProfile);
      RefreshFormalFractalSignals();
      ChartRedraw();
      PrintFormat("[DRAW_CHAN_SOURCE] DRAW_COMPLETE symbol=%s profile=%s revs=%s|%s|%s|%s|%s",
                  _Symbol, SourceProfileName(g_activeProfile), g_lastRevision1, g_lastRevision2, g_lastRevision3, g_lastRevision4, g_lastRevision5);
      EventKillTimer();
      int refreshInterval = EffectiveRefreshSeconds();
      if(refreshInterval > 0)
         EventSetTimer(refreshInterval);
   }
}

//+------------------------------------------------------------------+
//| 初始化                                                           |
//+------------------------------------------------------------------+
int OnInit()
{
   g_drawStage = 0;
   EventSetMillisecondTimer(50);
   return INIT_SUCCEEDED;
}

//+------------------------------------------------------------------+
//| OnCalculate (每个 tick 触发)                                      |
//+------------------------------------------------------------------+
int OnCalculate(const int rates_total,
                const int prev_calculated,
                const datetime &time[],
                const double &open[],
                const double &high[],
                const double &low[],
                const double &close[],
                const long &tick_volume[],
                const long &volume[],
                const int &spread[])
{
   return rates_total;
}

//+------------------------------------------------------------------+
//| 定时器处理：按设置周期定期刷新 JSON 并绘制                         |
//+------------------------------------------------------------------+
void OnTimer()
{
   if(IsStopped())
      return;

   if(g_drawStage >= 6)
   {
      RefreshFormalFractalSignals();
      g_drawStage = 0;
      EventKillTimer();
      EventSetMillisecondTimer(50);
   }
   DrawNextStage();
}

//+------------------------------------------------------------------+
//| 反初始化：取消定时器                                              |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
   EventKillTimer();
   // Keep objects and revision metadata for the next chart-period instance.
   // Its normal slot reconciliation reuses unchanged lines in place.
   if(reason == REASON_CHARTCHANGE)
      return;
   ClearFractalObjects();
   ClearAllLineObjects();
}
//+------------------------------------------------------------------+
