import type { XlsForm } from '../utils/xlsForm';

const q = (type: string, name: string, label: string, more: Record<string, string> = {}) => ({
  type,
  name,
  label,
  ...more,
});
const option = (list_name: string, name: string, label: string, more: Record<string, string> = {}) => ({
  list_name,
  name,
  label,
  ...more,
});

/**
 * A short household survey to try the page with. It deploys in Kobo, and has
 * the mistakes that only show once someone is interviewed: a condition no one
 * can meet, a constraint the wrong way round, a district with no villages.
 */
export const SAMPLE_FORM: XlsForm = {
  survey: [
    q('start', 'start', ''),
    q('end', 'end', ''),
    q('text', 'enumerator', 'Enumerator name', { required: 'yes' }),
    q('select_one yes_no', 'consent', 'Do you agree to take part?', { required: 'yes' }),
    q('begin_group', 'household', 'Household', { relevant: "${consent} = 'yes'" }),
    q('select_one district', 'district', 'Which district do you live in?', { required: 'yes' }),
    q('select_one village', 'village', 'Which village?', {
      required: 'yes',
      choice_filter: 'district = ${district}',
    }),
    q('integer', 'head_age', 'How old is the head of the household?', {
      required: 'yes',
      constraint: '. >= 18 and . <= 110',
    }),
    q('integer', 'hh_size', 'How many people live in this household?', {
      required: 'yes',
      constraint: '. >= 1 and . <= 30',
    }),
    q('integer', 'children', 'How many of them are under 5?', { constraint: '. >= 0 and . <= ${hh_size}' }),
    q('text', 'children_school', 'Why are the older children not in school?', {
      relevant: '${children} > 0 and ${children} > ${hh_size}',
    }),
    q('select_one water', 'water', 'Where do you get your drinking water?', { required: 'yes' }),
    q('text', 'water_other', 'Which other source?', { relevant: "${water} = 'Other'" }),
    q('integer', 'water_minutes', 'How many minutes does it take to fetch water?', {
      required: 'yes',
      constraint: '. < 0 and . > 300',
    }),
    q('integer', 'income', 'What was your household’s income last month?'),
    q('text', 'needs', 'What does your household need most right now?'),
    q('end_group', '', ''),
  ],
  choices: [
    option('yes_no', 'yes', 'Yes'),
    option('yes_no', 'no', 'No'),
    option('district', 'north', 'North'),
    option('district', 'south', 'South'),
    option('district', 'east', 'East'),
    option('village', 'v1', 'Riverside', { district: 'north' }),
    option('village', 'v2', 'Old Market', { district: 'north' }),
    option('village', 'v3', 'Hilltop', { district: 'south' }),
    option('water', 'piped', 'Piped water'),
    option('water', 'well', 'Protected well'),
    option('water', 'river', 'River or lake'),
    option('water', 'other', 'Other'),
  ],
  has_audit: false,
};
